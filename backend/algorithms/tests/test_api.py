from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.db import DatabaseError, connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient, APITransactionTestCase
import torch

from algorithms.artifacts import register_weights
from algorithms.models import (
    Algorithm, AnalysisRun, ModelVersion, SectionModelConfig, SectionModelInput, TestSection, WindowResult,
)
from algorithms.runtimes.lstm_ae import LSTMArchitecture, LSTMAutoencoder
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun


class AnalysisApiTests(APITransactionTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        threads = torch.get_num_threads()
        torch.set_num_threads(1)
        cls.addClassCleanup(torch.set_num_threads, threads)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = override_settings(MEDIA_ROOT=directory.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.admin = get_user_model().objects.create_superuser(username="api-admin")
        self.reader = get_user_model().objects.create_user(username="api-reader")
        device = DeviceType.objects.create(name="Device")
        self.definition = TestDefinition.objects.create(name="Test", device_type=device, sample_rate_hz=1000)
        batch = MeasurementBatch.objects.create(recorded_by=self.admin)
        serial = DeviceRun.objects.create(batch=batch, device_type=device, serial_number="API-001")
        self.test_run = TestRun.objects.create(test=self.definition, device_run=serial, recorded_by=self.admin)
        signal = SignalDefinition.objects.create(test=self.definition, name="current_a")
        SignalTrace.objects.create(test_run=self.test_run, signal_definition=signal, samples=[1, 2, 3, 4])
        algorithm, _ = Algorithm.objects.get_or_create(key="lstm_ae", defaults={"name": "LSTM Autoencoder"})
        self.version = ModelVersion.objects.create(
            algorithm=algorithm, version=1, architecture_params={"hidden_size": 2, "num_layers": 1, "dropout": 0},
            input_spec={"features": ["current_a"], "sample_rate_hz": 1000},
            preprocessing={"schema_version": 1, "steps": [{"type": "window", "size": 2, "tail": "drop"}]},
        )
        section = TestSection.objects.create(test=self.definition, name="Start", position=0, start_sample=0, end_sample=4)
        self.config = SectionModelConfig.objects.create(
            section=section, model_version=self.version, name="Current", threshold=2.5,
            stride=1, batch_size=2, inference_params={"reconstruction_repeats": 2},
        )
        SectionModelInput.objects.create(config=self.config, feature_name="current_a", signal=signal)
        self.runtime = SimpleNamespace(algorithm_key="lstm_ae", features=("current_a",), predict=self.predict)
        self.url = reverse("analysis-run-list")
        self.payload = {"test_run": str(self.test_run.pk), "config": str(self.config.pk)}
        self.client.force_authenticate(self.admin)

    def predict(self, data, *, reconstruction_repeats):
        self.assertFalse(connection.in_atomic_block)
        return SimpleNamespace(
            scores=torch.tensor(data, dtype=torch.float64).square().mean(dim=(1, 2)),
            reconstruction_repeats=reconstruction_repeats,
        )

    def create_analysis(self):
        with patch("algorithms.inference.load_model", return_value=self.runtime):
            response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response

    def grant(self, *permissions):
        for permission in permissions:
            app, code = permission.split(".", 1)
            self.reader.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))
        self.reader = get_user_model().objects.get(pk=self.reader.pk)
        self.client.force_authenticate(self.reader)

    def test_post_executes_and_gets_saved_detail_and_paginated_windows(self):
        response = self.create_analysis()
        analysis_id = response.data["id"]
        self.assertEqual((response.data["status"], response.data["window_count"], response.data["anomaly_count"]), (
            "succeeded", 3, 2,
        ))
        self.assertNotIn("settings_snapshot", response.data)
        detail_url = reverse("analysis-run-detail", args=[analysis_id])
        self.assertTrue(response["Location"].endswith(detail_url))
        detail = self.client.get(detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["settings_snapshot"]["inputs"][0]["feature_name"], "current_a")
        windows_url = reverse("analysis-run-windows", args=[analysis_id])
        windows = self.client.get(windows_url, {"page_size": 2})
        self.assertEqual((windows.status_code, windows.data["count"]), (200, 3))
        self.assertEqual([item["score"] for item in windows.data["results"]], [2.5, 6.5])
        self.assertEqual(windows.data["results"][1]["start_time_s"], 0.001)
        self.assertIsNotNone(windows.data["next"])
        last = self.client.get(windows_url, {"page_size": 2, "page": 2})
        self.assertEqual(last.data["results"][0]["end_time_s"], 0.004)
        self.assertIn("no-store", detail["Cache-Control"])

    def test_list_filters_by_source_configuration_and_execution_status(self):
        response = self.create_analysis()
        for params, count in (
            ({}, 1), ({"test_run": self.test_run.pk}, 1), ({"test_run": uuid4()}, 0),
            ({"config": self.config.pk}, 1), ({"status": "succeeded"}, 1), ({"status": "failed"}, 0),
        ):
            with self.subTest(params=params):
                result = self.client.get(self.url, params)
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.data["count"], count)
        for params in ({"status": "normal"}, {"test_run": "invalid"}):
            self.assertEqual(self.client.get(self.url, params).status_code, 400)
        self.assertNotIn("settings_snapshot", self.client.get(self.url).data["results"][0])
        self.assertEqual(str(response.data["id"]), str(AnalysisRun.objects.get().pk))

    def test_window_decision_filter_is_independent_of_analysis_status(self):
        response = self.create_analysis()
        url = reverse("analysis-run-windows", args=[response.data["id"]])
        for decision, count in (("normal", 1), ("anomaly", 2)):
            filtered = self.client.get(url, {"status": decision})
            self.assertEqual(filtered.status_code, 200)
            self.assertEqual(filtered.data["count"], count)
            self.assertTrue(all(row["status"] == decision for row in filtered.data["results"]))
        self.assertEqual(self.client.get(url, {"status": "succeeded"}).status_code, 400)

    def test_list_pagination_has_a_stable_order_when_timestamps_match(self):
        self.create_analysis()
        self.create_analysis()
        timestamp = AnalysisRun.objects.order_by("started_at").first().started_at
        AnalysisRun.objects.all().update(started_at=timestamp)
        expected = list(AnalysisRun.objects.order_by("-id").values_list("id", flat=True))
        first = self.client.get(self.url, {"page_size": 1})
        second = self.client.get(self.url, {"page_size": 1, "page": 2})
        self.assertEqual([first.data["results"][0]["id"], second.data["results"][0]["id"]], [str(key) for key in expected])

    def test_reads_never_execute_models_or_create_history(self):
        analysis_id = self.create_analysis().data["id"]
        with patch("algorithms.views.run_analysis") as execute:
            for url in (self.url, reverse("analysis-run-detail", args=[analysis_id]), reverse("analysis-run-windows", args=[analysis_id])):
                self.assertEqual(self.client.get(url).status_code, 200)
            execute.assert_not_called()
        self.assertEqual(AnalysisRun.objects.count(), 1)

    def test_invalid_ids_and_missing_fields_are_rejected_before_execution(self):
        for field, value in (("test_run", "invalid"), ("config", "invalid"), ("test_run", str(uuid4())), ("config", None)):
            with self.subTest(field=field, value=value), patch("algorithms.views.run_analysis") as execute:
                response = self.client.post(self.url, {**self.payload, field: value}, format="json")
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)
                execute.assert_not_called()
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 400)
        self.assertEqual(AnalysisRun.objects.count(), 0)

    def test_execution_settings_and_history_cannot_be_overridden_in_post(self):
        for field, value in (("threshold", 0), ("model_version", str(self.version.pk)), ("stride", 10),
                             ("settings_snapshot", {}), ("id", str(uuid4())), ("status", "succeeded")):
            with self.subTest(field=field), patch("algorithms.views.run_analysis") as execute:
                response = self.client.post(self.url, {**self.payload, field: value}, format="json")
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data)
                execute.assert_not_called()

    def test_wrong_test_and_incomplete_configuration_create_no_attempt(self):
        other = TestDefinition.objects.create(name="Other", device_type=self.definition.device_type, sample_rate_hz=1000)
        self.config.section.test = other
        self.config.section.save()
        response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("config", response.data)
        self.config.section.test = self.definition
        self.config.section.save()
        self.config.inputs.all().delete()
        response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(AnalysisRun.objects.count(), 0)

    def test_data_failure_returns_the_failed_attempt_id_with_no_windows(self):
        SignalTrace.objects.all().delete()
        with patch("algorithms.inference.load_model") as load:
            response = self.client.post(self.url, self.payload, format="json")
            load.assert_not_called()
        self.assertEqual(response.status_code, 400)
        analysis = AnalysisRun.objects.get(pk=response.data["analysis_id"])
        self.assertEqual(analysis.status, AnalysisRun.Status.FAILED)
        self.assertEqual(analysis.windows.count(), 0)
        detail = self.client.get(reverse("analysis-run-detail", args=[analysis.pk]))
        self.assertEqual((detail.data["window_count"], detail.data["anomaly_count"]), (0, 0))

    def test_unexpected_runtime_failure_is_logged_without_leaking_diagnostics(self):
        def fail(*args, **kwargs):
            raise RuntimeError("Private diagnostic /app/models/private-weights.bin")

        self.runtime.predict = fail
        with patch("algorithms.inference.load_model", return_value=self.runtime), self.assertLogs("algorithms.views", level="ERROR"):
            response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 500)
        analysis = AnalysisRun.objects.get(pk=response.data["analysis_id"])
        self.assertIn("Private diagnostic", analysis.error_message)
        detail = self.client.get(reverse("analysis-run-detail", args=[analysis.pk]))
        self.assertEqual(detail.data["error_message"], "Analysis execution failed.")
        self.assertNotIn("Private diagnostic", str(response.data) + str(detail.data))

    def test_database_failure_before_start_returns_service_unavailable(self):
        with patch("algorithms.views.run_analysis", side_effect=DatabaseError("Private database diagnostic")):
            with self.assertLogs("algorithms.views", level="ERROR"):
                response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("Private", str(response.data))

    def test_database_outage_during_input_lookup_also_returns_service_unavailable(self):
        with patch("django.db.models.query.QuerySet.get", side_effect=DatabaseError("Private connection error")):
            with patch("algorithms.views.run_analysis") as execute, self.assertLogs("algorithms.views", level="ERROR"):
                response = self.client.post(self.url, self.payload, format="json")
                execute.assert_not_called()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("Private", str(response.data))
        self.assertEqual(AnalysisRun.objects.count(), 0)

    def test_anonymous_and_unprivileged_users_cannot_start_or_read(self):
        analysis_id = self.create_analysis().data["id"]
        urls = (self.url, reverse("analysis-run-detail", args=[analysis_id]), reverse("analysis-run-windows", args=[analysis_id]))
        for user in (None, self.reader):
            self.client.force_authenticate(user)
            with patch("algorithms.views.run_analysis") as execute:
                self.assertEqual(self.client.post(self.url, self.payload, format="json").status_code, 403)
                for url in urls:
                    self.assertEqual(self.client.get(url).status_code, 403)
                execute.assert_not_called()

    def test_create_requires_source_and_configuration_read_permissions(self):
        self.grant("algorithms.add_analysisrun", "algorithms.view_analysisrun")
        with patch("algorithms.views.run_analysis") as execute:
            self.assertEqual(self.client.post(self.url, self.payload, format="json").status_code, 403)
            execute.assert_not_called()
        self.grant("devices.view_testrun", "algorithms.view_sectionmodelconfig")
        self.assertEqual(self.create_analysis().status_code, 201)

    def test_window_read_requires_its_own_permission(self):
        analysis_id = self.create_analysis().data["id"]
        self.grant("algorithms.view_analysisrun")
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(reverse("analysis-run-detail", args=[analysis_id])).status_code, 200)
        url = reverse("analysis-run-windows", args=[analysis_id])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("algorithms.view_windowresult")
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_session_authenticated_post_requires_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.admin)
        with patch("algorithms.views.run_analysis") as execute:
            self.assertEqual(client.post(self.url, self.payload, format="json").status_code, 403)
            execute.assert_not_called()
        client.get(reverse("auth-csrf"))
        with patch("algorithms.inference.load_model", return_value=self.runtime):
            response = client.post(self.url, self.payload, format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)
        self.assertEqual(response.status_code, 201)

    def test_history_is_read_only_and_unknown_ids_return_not_found(self):
        analysis_id = self.create_analysis().data["id"]
        url = reverse("analysis-run-detail", args=[analysis_id])
        for method in (self.client.put, self.client.patch, self.client.delete):
            self.assertEqual(method(url, {"threshold": 100}, format="json").status_code, 405)
        for key in (uuid4(), "invalid"):
            self.assertEqual(self.client.get(reverse("analysis-run-detail", args=[key])).status_code, 404)
            self.assertEqual(self.client.get(reverse("analysis-run-windows", args=[key])).status_code, 404)
        self.assertEqual(AnalysisRun.objects.get().threshold, 2.5)

    def test_window_pagination_is_bounded_and_avoids_parent_queries_per_row(self):
        analysis_id = self.create_analysis().data["id"]
        analysis = AnalysisRun.objects.get(pk=analysis_id)
        WindowResult.objects.bulk_create([
            WindowResult(analysis_run=analysis, start_sample=index, end_sample=index + 2, score=0, status="normal")
            for index in range(10, 160)
        ])
        url = reverse("analysis-run-windows", args=[analysis_id])
        with CaptureQueriesContext(connection) as small:
            first = self.client.get(url, {"page_size": 1})
        with CaptureQueriesContext(connection) as large:
            second = self.client.get(url, {"page_size": 1000})
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(len(second.data["results"]), 100)
        self.assertEqual(len(small), len(large))

    def test_real_weights_http_execution_and_public_snapshot(self):
        model = LSTMAutoencoder(LSTMArchitecture(2, 1, 0), ("current_a",))
        stream = BytesIO()
        torch.save(model.state_dict(), stream)
        artifact = register_weights(self.version.pk, ContentFile(stream.getvalue()), device_folder="device")
        response = self.client.post(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        analysis = AnalysisRun.objects.get(pk=response.data["id"])
        self.assertEqual(analysis.windows.count(), 3)
        detail = self.client.get(reverse("analysis-run-detail", args=[analysis.pk]))
        self.assertNotIn("weights", detail.data["settings_snapshot"]["model"])
        self.assertEqual(analysis.settings_snapshot["model"]["weights"]["file"], artifact.file.name)

    def test_saved_threshold_and_time_survive_live_setting_edits(self):
        analysis_id = self.create_analysis().data["id"]
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, name="Changed configuration")
        TestSection.objects.filter(pk=self.config.section_id).update(name="Changed section")
        TestRun.objects.filter(pk=self.test_run.pk).update(sample_rate_hz=500)
        detail = self.client.get(reverse("analysis-run-detail", args=[analysis_id]))
        windows = self.client.get(reverse("analysis-run-windows", args=[analysis_id]))
        self.assertEqual(detail.data["threshold"], 2.5)
        self.assertEqual((detail.data["section_name"], detail.data["config_name"]), ("Start", "Current"))
        self.assertEqual(windows.data["results"][0]["end_time_s"], 0.002)
        self.assertEqual(windows.data["results"][1]["status"], "anomaly")

    def test_available_configurations_are_scoped_to_an_explicit_test(self):
        url = reverse("section-model-config-list")
        response = self.client.get(url, {"test": self.definition.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["results"], [{
            "id": str(self.config.pk), "name": "Current", "section_name": "Start",
            "algorithm_name": self.version.algorithm.name, "model_version_number": 1,
            "signal_names": ["current_a"],
        }])
        self.assertEqual(self.client.get(url, {"test": uuid4()}).data["count"], 0)
        self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.get(url, {"test": "invalid"}).status_code, 400)

    def test_configuration_api_is_read_only_and_permission_controlled(self):
        url = reverse("section-model-config-list")
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 405)
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get(url, {"test": self.definition.pk}).status_code, 403)
        self.grant("algorithms.view_sectionmodelconfig")
        self.assertEqual(self.client.get(url, {"test": self.definition.pk}).status_code, 200)
        self.assertEqual(AnalysisRun.objects.count(), 0)
