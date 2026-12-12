from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APITestCase

from algorithms.models import Algorithm, AnalysisRun, ModelVersion, SectionModelConfig, TestSection, WindowResult
from devices.models import DeviceRun, DeviceType, MeasurementBatch, TestDefinition, TestRun


class AnalysisApiTests(APITestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username="api-admin")
        self.reader = get_user_model().objects.create_user(username="api-reader")
        device = DeviceType.objects.create(name="Device")
        definition = TestDefinition.objects.create(name="Test", device_type=device, sample_rate_hz=1000)
        batch = MeasurementBatch.objects.create(recorded_by=self.admin)
        serial = DeviceRun.objects.create(batch=batch, device_type=device, serial_number="API-001")
        self.test_run = TestRun.objects.create(test=definition, device_run=serial, recorded_by=self.admin)
        algorithm, _ = Algorithm.objects.get_or_create(key="lstm_ae", defaults={"name": "LSTM Autoencoder"})
        version = ModelVersion.objects.create(
            algorithm=algorithm, version=1, architecture_params={"hidden_size": 2, "num_layers": 1, "dropout": 0},
            input_spec={"features": ["current_a"], "sample_rate_hz": 1000},
            preprocessing={"schema_version": 1, "steps": [{"type": "window", "size": 2, "tail": "drop"}]},
        )
        section = TestSection.objects.create(test=definition, name="Start", position=0, start_sample=0, end_sample=4)
        self.config = SectionModelConfig.objects.create(
            section=section, model_version=version, name="Current", threshold=2.5, critical_threshold=2.5,
            stride=1, batch_size=2, inference_params={"reconstruction_repeats": 2},
        )
        timestamp = timezone.now()
        self.analysis = AnalysisRun.objects.create(
            test_run=self.test_run, config=self.config, model_version=version, threshold=2.5,
            status="succeeded", started_at=timestamp, finished_at=timestamp,
            settings_snapshot={"config_name": "Current", "section": {"name": "Start"},
                               "model": {"algorithm_key": "lstm_ae", "version": 1,
                                         "weights": {"file": "/private/model.bin"}},
                               "inputs": [{"feature_name": "current_a", "signal_name": "current_a"}]},
        )
        WindowResult.objects.bulk_create([
            WindowResult(analysis_run=self.analysis, start_sample=index, end_sample=index + 2,
                         score=score, status="normal" if index == 0 else "anomaly")
            for index, score in enumerate((2.5, 6.5, 12.5))
        ])
        self.detail_url = reverse("analysis-run-detail", args=[self.analysis.pk])
        self.windows_url = reverse("analysis-run-windows", args=[self.analysis.pk])
        self.client.force_authenticate(self.admin)

    def grant(self, *permissions):
        for permission in permissions:
            app, code = permission.split(".", 1)
            self.reader.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))
        self.reader = get_user_model().objects.get(pk=self.reader.pk)
        self.client.force_authenticate(self.reader)

    def test_saved_detail_and_paginated_windows(self):
        detail = self.client.get(self.detail_url)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual((detail.data["window_count"], detail.data["anomaly_count"]), (3, 2))
        self.assertEqual(detail.data["source_sample_rate_hz"], self.test_run.sample_rate_hz)
        self.assertNotIn("weights", detail.data["settings_snapshot"]["model"])
        self.assertIn("no-store", detail["Cache-Control"])
        windows = self.client.get(self.windows_url, {"page_size": 2})
        self.assertEqual((windows.status_code, windows.data["count"]), (200, 3))
        self.assertEqual([row["score"] for row in windows.data["results"]], [2.5, 6.5])
        self.assertEqual(windows.data["results"][1]["start_time_s"], 0.001)
        self.assertIsNotNone(windows.data["next"])
        last = self.client.get(self.windows_url, {"page_size": 2, "page": 2})
        self.assertEqual(last.data["results"][0]["end_time_s"], 0.004)
        self.assertEqual(AnalysisRun.objects.count(), 1)

    def test_standalone_execution_history_and_config_choices_are_removed(self):
        for url in ("/api/analysis-runs/", "/api/section-model-configs/"):
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.post(url, {}, format="json").status_code, 404)
        self.assertEqual(AnalysisRun.objects.count(), 1)

    def test_anonymous_and_unprivileged_users_cannot_read(self):
        for user in (None, self.reader):
            self.client.force_authenticate(user)
            for url in (self.detail_url, self.windows_url):
                self.assertEqual(self.client.get(url).status_code, 403)

    def test_failed_attempt_hides_private_diagnostics(self):
        AnalysisRun.objects.filter(pk=self.analysis.pk).update(status="failed", error_message="Private /app/models/weights.bin")
        result = self.client.get(self.detail_url)
        self.assertEqual(result.data["error_message"], "Analysis execution failed.")
        self.assertNotIn("Private", str(result.data))
        self.assertNotIn("/app/models", str(result.data))

    def test_window_severity_uses_saved_upper_threshold_and_keeps_old_history_unclassified(self):
        self.assertIsNone(self.client.get(self.detail_url).data["critical_threshold"])
        result = self.client.get(self.windows_url)
        self.assertEqual([row["severity"] for row in result.data["results"]], ["normal", "anomaly", "anomaly"])
        AnalysisRun.objects.filter(pk=self.analysis.pk).update(critical_threshold=6.5)
        SectionModelConfig.objects.filter(pk=self.config.pk).update(critical_threshold=100)
        result = self.client.get(self.windows_url)
        self.assertEqual([row["severity"] for row in result.data["results"]], ["normal", "warning", "critical"])
        self.assertEqual(self.client.get(self.detail_url).data["critical_threshold"], 6.5)

    def test_window_decision_filter_is_independent_of_analysis_status(self):
        url = self.windows_url
        for decision, count in (("normal", 1), ("anomaly", 2)):
            filtered = self.client.get(url, {"status": decision})
            self.assertEqual(filtered.status_code, 200)
            self.assertEqual(filtered.data["count"], count)
            self.assertTrue(all(row["status"] == decision for row in filtered.data["results"]))
        self.assertEqual(self.client.get(url, {"status": "succeeded"}).status_code, 400)

    def test_window_read_requires_its_own_permission(self):
        analysis_id = self.analysis.pk
        self.grant("algorithms.view_analysisrun")
        self.assertEqual(self.client.get(reverse("analysis-run-detail", args=[analysis_id])).status_code, 200)
        url = reverse("analysis-run-windows", args=[analysis_id])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant("algorithms.view_windowresult")
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_history_is_read_only_and_unknown_ids_return_not_found(self):
        analysis_id = self.analysis.pk
        url = reverse("analysis-run-detail", args=[analysis_id])
        for method in (self.client.post, self.client.put, self.client.patch, self.client.delete):
            self.assertEqual(method(url, {"threshold": 100}, format="json").status_code, 405)
        for key in (uuid4(), "invalid"):
            self.assertEqual(self.client.get(reverse("analysis-run-detail", args=[key])).status_code, 404)
            self.assertEqual(self.client.get(reverse("analysis-run-windows", args=[key])).status_code, 404)
        self.assertEqual(AnalysisRun.objects.get().threshold, 2.5)

    def test_window_pagination_is_bounded_and_avoids_parent_queries_per_row(self):
        analysis_id = self.analysis.pk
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

    def test_saved_threshold_and_time_survive_live_setting_edits(self):
        analysis_id = self.analysis.pk
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100, name="Changed configuration")
        TestSection.objects.filter(pk=self.config.section_id).update(name="Changed section")
        TestDefinition.objects.filter(pk=self.test_run.test_id).update(sample_rate_hz=500)
        detail = self.client.get(reverse("analysis-run-detail", args=[analysis_id]))
        windows = self.client.get(reverse("analysis-run-windows", args=[analysis_id]))
        self.assertEqual(detail.data["threshold"], 2.5)
        self.assertEqual((detail.data["section_name"], detail.data["config_name"]), ("Start", "Current"))
        self.assertEqual(windows.data["results"][0]["end_time_s"], 0.002)
        self.assertEqual(windows.data["results"][1]["status"], "anomaly")
