from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase
import torch

from algorithms.analysis_jobs.jobs import create_batch_job
from algorithms.models import Algorithm, AnalysisJob, ModelArtifact, ModelVersion, TestSection
from algorithms.runtimes.lstm_ae import LSTMArchitecture, LSTMAutoencoder
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, TestDefinition, TestRun


class ConfigurationApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(username="section-admin")
        device = DeviceType.objects.create(name="Tester")
        cls.test = TestDefinition.objects.create(device_type=device, name="Pressure", sample_rate_hz=100)
        cls.other = TestDefinition.objects.create(device_type=device, name="Other", sample_rate_hz=100)
        cls.signal = SignalDefinition.objects.create(test=cls.test, name="Pressure")
        cls.foreign_signal = SignalDefinition.objects.create(test=cls.other, name="Pressure")

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings_override = override_settings(MEDIA_ROOT=folder.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        self.client.force_authenticate(self.admin)

    def create_model(self, *, contents=None, preprocessing=None, version=1, validated=True):
        if contents is None:
            buffer = BytesIO()
            torch.save(LSTMAutoencoder(LSTMArchitecture(2, 1, 0), ("measurement",)).state_dict(), buffer)
            contents = buffer.getvalue()
        artifact = ModelArtifact(size_bytes=len(contents))
        artifact.file.save(f"model-{version}.bin", ContentFile(contents), save=True)
        return ModelVersion.objects.create(
            algorithm=Algorithm.objects.get(key="lstm_ae"), version=version,
            architecture_params={"hidden_size": 2, "num_layers": 1, "dropout": 0},
            input_spec={"features": ["measurement"], "sample_rate_hz": 50},
            preprocessing=preprocessing or {"schema_version": 1, "steps": [
                {"type": "resample", "method": "mean"}, {"type": "window", "size": 3, "tail": "reject"},
            ]},
            weights=artifact,
            weights_validated_at=timezone.now() if validated else None,
        )

    def add_section(self, **extra):
        return self.client.post(reverse("test-section-list"), {
            "test": str(self.test.pk), "name": "Hold", "start_sample": 0, "end_sample": 9, **extra,
        }, format="json")

    def add_config(self, section_id, model, **extra):
        return self.client.post(reverse("section-configuration-list"), {
            "section": section_id, "name": "Main", "model_version": str(model.pk), "threshold": 0.3,
            "critical_threshold": 0.6, "stride": 2, "batch_size": 4,
            "inference_params": {"reconstruction_repeats": 1},
            "inputs": [{"feature_name": "measurement", "signal": str(self.signal.pk)}], **extra,
        }, format="json")

    def reorder_sections(self, previous, requested):
        return self.client.patch(reverse("test-section-list") + "reorder/", {
            "test": str(self.test.pk), "previous_order": previous, "section_ids": requested,
        }, format="json")

    def test_sections_can_be_managed_without_a_model_and_filtered_by_test(self):
        self.assertEqual(self.add_section(end_sample=0).status_code, 400)
        first = self.add_section()
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual((first.data["position"], first.data["configuration_count"]), (0, 0))
        self.assertEqual(self.add_section().status_code, 400)
        second = self.add_section(name="Release", start_sample=9, end_sample=12)
        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(second.data["position"], 1)
        self.assertEqual(self.add_section(test=str(self.other.pk)).status_code, 201)
        rows = self.client.get(reverse("test-section-list"), {"test": str(self.test.pk)}).data["results"]
        self.assertEqual([row["name"] for row in rows], ["Hold", "Release"])
        url = reverse("test-section-detail", args=[first.data["id"]])
        self.assertEqual(self.client.patch(url, {"test": str(self.other.pk)}, format="json").status_code, 400)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_reorder_persists_dense_positions_without_touching_other_tests(self):
        first = self.add_section(position=0).data["id"]
        second = self.add_section(name="Release", start_sample=9, end_sample=12, position=4).data["id"]
        other = self.add_section(test=str(self.other.pk), position=7).data["id"]

        response = self.reorder_sections([first, second], [second, first])

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([(row["id"], row["position"]) for row in response.data], [(second, 0), (first, 1)])
        rows = self.client.get(reverse("test-section-list"), {"test": str(self.test.pk)}).data["results"]
        self.assertEqual([(row["id"], row["position"], row["start_sample"]) for row in rows],
                         [(second, 0, 9), (first, 1, 0)])
        self.assertEqual(TestSection.objects.get(pk=other).position, 7)

    def test_order_snapshot_returns_full_order_for_one_test(self):
        first = self.add_section().data["id"]
        second = self.add_section(name="Release", start_sample=9, end_sample=12).data["id"]
        self.add_section(test=str(self.other.pk))
        response = self.client.get(reverse("test-section-list") + "reorder/", {
            "test": str(self.test.pk), "page_size": 1,
        })
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([row["id"] for row in response.data], [first, second])

    def test_reorder_requires_read_permission_as_well_as_change_permission(self):
        section_id = self.add_section().data["id"]
        user = get_user_model().objects.create_user(username="section-change-only")
        user.user_permissions.add(*Permission.objects.filter(codename__in=("change_testsection", "view_testdefinition")))
        self.client.force_authenticate(user)
        self.assertEqual(self.reorder_sections([section_id], [section_id]).status_code, 403)

    def test_reorder_rejects_stale_incomplete_or_foreign_order_without_writing(self):
        first = self.add_section().data["id"]
        second = self.add_section(name="Release", start_sample=9, end_sample=12).data["id"]
        third = self.add_section(name="Idle", start_sample=12, end_sample=14).data["id"]
        other = self.add_section(test=str(self.other.pk)).data["id"]
        original = [first, second, third]
        for previous, requested, expected in (
            ([second, first, third], [third, first, second], 409),
            ([first, second], [second, first], 409),
            ([first, other, third], [other, first, third], 409),
            (original, [second, second, third], 400),
            (original, [first, "not-a-uuid", third], 400),
        ):
            with self.subTest(previous=previous, requested=requested):
                result = self.reorder_sections(previous, requested)
                self.assertEqual(result.status_code, expected, result.data)
                rows = TestSection.objects.filter(test=self.test).order_by("position")
                self.assertEqual([str(row.pk) for row in rows], original)

    def test_model_configuration_validates_checkpoint_inputs_windows_and_updates(self):
        model = self.create_model()
        corrupt_model = self.create_model(contents=b"not a tensor checkpoint", version=2, validated=False)
        unconfigured = self.create_model(
            preprocessing={"schema_version": 1, "steps": [{"type": "resample", "method": "mean"}]},
            version=3, validated=False,
        )
        rows = self.client.get(reverse("model-version-list")).data["results"]
        self.assertEqual({row["id"] for row in rows}, {str(model.pk)})
        self.assertNotIn("weights", rows[0])
        section_id = self.add_section().data["id"]
        self.assertIn("model_version", self.add_config(section_id, unconfigured).data)
        self.assertIn("model_version", self.add_config(section_id, corrupt_model).data)
        self.assertIn("model_version", self.add_config(section_id, model, stride=3).data)
        self.assertIn("critical_threshold", self.add_config(section_id, model, critical_threshold=0.2).data)
        foreign = [{"feature_name": "measurement", "signal": str(self.foreign_signal.pk)}]
        self.assertIn("inputs", self.add_config(section_id, model, inputs=foreign).data)
        response = self.add_config(section_id, model)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["inputs"][0]["signal_name"], "Pressure")
        self.assertEqual(self.add_config(section_id, model, name="Secondary").status_code, 201)
        config_url = reverse("section-configuration-detail", args=[response.data["id"]])
        self.assertEqual(self.client.patch(config_url, {"threshold": 0.4}, format="json").status_code, 200)
        invalid = self.client.patch(config_url, {"inputs": [{"feature_name": "measurement"}]}, format="json")
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(self.client.get(config_url).json()["inputs"][0]["signal"], str(self.signal.pk))
        section_url = reverse("test-section-detail", args=[section_id])
        self.assertEqual(self.client.patch(section_url, {"end_sample": 7}, format="json").status_code, 400)
        self.assertEqual(self.client.get(section_url).data["end_sample"], 9)
        self.assertEqual(self.client.patch(section_url, {"end_sample": 6}, format="json").status_code, 200)
        self.assertEqual(self.client.delete(section_url).status_code, 409)

    def test_queued_and_running_jobs_block_edits_to_their_test_only(self):
        section_id = self.add_section().data["id"]
        model = self.create_model()
        config_id = self.add_config(section_id, model).data["id"]
        batch = MeasurementBatch.objects.create(recorded_by=self.admin)
        serial = DeviceRun.objects.create(batch=batch, device_type=self.test.device_type, serial_number="TEST-1")
        TestRun.objects.create(test=self.test, device_run=serial)
        job = create_batch_job(batch.pk, [self.test.pk], self.admin)
        section_url = reverse("test-section-detail", args=[section_id])
        config_url = reverse("section-configuration-detail", args=[config_id])
        self.assertEqual(self.client.patch(section_url, {"name": "Blocked"}, format="json").status_code, 409)
        self.assertEqual(self.reorder_sections([section_id], [section_id]).status_code, 409)
        self.assertEqual(self.add_section(test=str(self.other.pk)).status_code, 201)
        job.status = AnalysisJob.Status.RUNNING
        job.save(update_fields=["status"])
        self.assertEqual(self.client.patch(config_url, {"threshold": 0.4}, format="json").status_code, 409)
        job.status = AnalysisJob.Status.COMPLETED
        job.save(update_fields=["status"])
        self.assertEqual(self.client.patch(config_url, {"threshold": 0.4}, format="json").status_code, 200)
        self.assertEqual(self.client.delete(config_url).status_code, 409)

    def test_section_read_permission_does_not_grant_writes_or_model_access(self):
        section_id = self.add_section().data["id"]
        user = get_user_model().objects.create_user(username="section-reader")
        user.user_permissions.add(*Permission.objects.filter(codename__in=("view_testsection", "view_testdefinition")))
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get(reverse("test-section-list")).status_code, 200)
        self.assertEqual(self.add_section(name="Denied").status_code, 403)
        self.assertEqual(self.reorder_sections([section_id], [section_id]).status_code, 403)
        self.assertEqual(self.client.get(reverse("section-configuration-list")).status_code, 403)
        self.assertEqual(self.client.get(reverse("model-version-list")).status_code, 403)
        self.assertEqual(TestSection.objects.count(), 1)
