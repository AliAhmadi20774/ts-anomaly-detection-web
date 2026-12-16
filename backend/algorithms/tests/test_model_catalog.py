from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from algorithms.models import Algorithm, ModelArtifact, ModelVersion, SectionModelConfig, TestSection
from devices.models import DeviceType, TestDefinition


class ModelCatalogTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(username="catalog-admin")
        cls.algorithm = Algorithm.objects.get(key="lstm_ae")
        cls.device = DeviceType.objects.create(name="Pump")
        cls.other_device = DeviceType.objects.create(name="Fan")
        cls.pump_test = TestDefinition.objects.create(name="Startup", device_type=cls.device, sample_rate_hz=1000)
        cls.fan_test = TestDefinition.objects.create(name="Spin", device_type=cls.other_device, sample_rate_hz=1000)
        cls.start = TestSection.objects.create(test=cls.pump_test, name="Prime", position=0, start_sample=0, end_sample=100)
        cls.spin = TestSection.objects.create(test=cls.fan_test, name="Begin", position=0, start_sample=0, end_sample=100)
        cls.artifact = ModelArtifact.objects.create(file="lstm_ae/v11/weights.bin", size_bytes=1)
        cls.shared = ModelVersion.objects.create(
            algorithm=cls.algorithm, version=11, display_name="Pump Startup", trained_for=cls.start,
            input_spec={"sample_rate_hz": 500, "features": ["current_a"]}, weights=cls.artifact,
            weights_validated_at=timezone.now(),
        )
        cls.unassigned = ModelVersion.objects.create(
            algorithm=cls.algorithm, version=12, trained_for=cls.start,
            input_spec={"sample_rate_hz": 1000, "features": ["voltage_v"]},
        )
        for name, section in (("First", cls.start), ("Second", cls.start), ("Shared", cls.spin)):
            SectionModelConfig.objects.create(
                name=name, section=section, model_version=cls.shared, threshold=1, critical_threshold=2,
                stride=1, batch_size=1, inference_params={"reconstruction_repeats": 1},
            )

    def setUp(self):
        self.client.force_authenticate(self.admin)
        self.url = reverse("managed-model-list")

    def results(self, **filters):
        response = self.client.get(self.url, filters)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], len(response.data["results"]))
        return response.data["results"]

    def test_cascade_filters_only_current_usage_and_does_not_duplicate_shared_versions(self):
        filters = {"device_type": self.device.pk, "test": self.pump_test.pk, "section": self.start.pk}
        row, = self.results(**filters)
        self.assertEqual(row["id"], str(self.shared.pk))
        self.assertEqual(row["used_in_count"], 2)
        self.assertEqual(row["trained_for"]["id"], str(self.start.pk))
        self.assertNotIn("used_in", row)
        self.assertEqual(self.results(**(filters | {"device_type": self.other_device.pk})), [])
        unassigned, = self.results(usage="unassigned", status="awaiting_weights")
        self.assertEqual(unassigned["id"], str(self.unassigned.pk))
        detail = self.client.get(reverse("managed-model-detail", args=[self.shared.pk])).data
        self.assertEqual({section["id"] for section in detail["used_in"]}, {str(self.start.pk), str(self.spin.pk)})

    def test_search_and_advanced_filters_apply_before_pagination(self):
        for search in ("pump startup", "v11", "CURRENT_A"):
            with self.subTest(search=search):
                response = self.client.get(self.url, {
                    "search": search, "sample_rate_hz": 500, "status": "ready", "algorithm": "lstm_ae", "page_size": 1,
                })
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["count"], 1)
                self.assertEqual(response.data["results"][0]["id"], str(self.shared.pk))
        self.assertEqual(self.results(sample_rate_hz=1000, status="ready"), [])
        self.assertEqual(self.client.get(self.url, {"sample_rate_hz": "NaN"}).status_code, 400)

    def test_edit_catalog_metadata_keeps_weights_and_usage(self):
        url = reverse("managed-model-metadata", args=[self.shared.pk])
        response = self.client.patch(url, {"display_name": "New name", "trained_for_id": str(self.spin.pk)}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["trained_for"]["id"], str(self.spin.pk))
        self.assertEqual(response.data["used_in_count"], 2)
        self.shared.refresh_from_db()
        self.assertEqual(self.shared.display_name, "New name")
        self.assertEqual(self.shared.weights_id, self.artifact.pk)
        self.assertIsNotNone(self.shared.weights_validated_at)
        self.assertEqual(self.shared.version, 11)

    def test_model_read_permission_does_not_grant_section_access(self):
        reader = get_user_model().objects.create_user(username="catalog-reader")
        reader.user_permissions.add(
            Permission.objects.get(content_type__app_label="algorithms", codename="view_modelversion"),
        )
        self.client.force_authenticate(reader)
        row, = self.results(search="v11")
        self.assertIsNone(row["trained_for"])
        self.assertIsNone(row["used_in_count"])
        detail = self.client.get(reverse("managed-model-detail", args=[self.shared.pk])).data
        self.assertIsNone(detail["used_in"])
        self.assertEqual(self.client.get(self.url, {"section": self.start.pk}).status_code, 403)
        self.assertEqual(self.client.patch(reverse("managed-model-metadata", args=[self.shared.pk]), {
            "display_name": "Denied",
        }).status_code, 403)
