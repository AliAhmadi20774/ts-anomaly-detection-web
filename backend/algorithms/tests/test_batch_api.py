from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.db import DatabaseError, connection, connections, transaction
from django.urls import reverse
from django.utils import timezone
from django.test import override_settings
from rest_framework.test import APIClient, APITransactionTestCase
import torch
from pypdf import PdfReader

from algorithms.analysis_jobs.execution import _begin_task
from algorithms.analysis_jobs.jobs import AnalysisAlreadyRunning, create_analysis_job, interrupt_stale_jobs, process_next_job
from algorithms.services.inference import AnalysisLeaseLostError, PreparedSection, _read_configuration, begin_analysis, save_analysis_result
from algorithms.services.model_cache import model_cache
from algorithms.models import (
    Algorithm, AnalysisRun, AnalysisJob, AnalysisJobTask, ModelVersion,
    SectionModelConfig, SectionModelInput, TestSection, WindowResult,
)
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun


class BatchAnalysisApiTests(APITransactionTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        threads = torch.get_num_threads()
        torch.set_num_threads(1)
        cls.addClassCleanup(torch.set_num_threads, threads)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.media_root = directory.name
        media = override_settings(MEDIA_ROOT=directory.name)
        media.enable()
        self.addCleanup(media.disable)
        model_cache.clear()
        self.addCleanup(model_cache.clear)
        self.admin = get_user_model().objects.create_superuser(username="batch-api-admin")
        self.reader = get_user_model().objects.create_user(username="batch-api-reader")
        self.device = DeviceType.objects.create(name="Device")
        self.test = TestDefinition.objects.create(name="Current test", device_type=self.device, sample_rate_hz=1000)
        self.other = TestDefinition.objects.create(name="Other test", device_type=self.device, sample_rate_hz=1000)
        self.batch = MeasurementBatch.objects.create(recorded_by=self.admin)
        self.signal = SignalDefinition.objects.create(test=self.test, name="current_a")
        self.runs = []
        for index in range(2):
            serial = DeviceRun.objects.create(batch=self.batch, device_type=self.device, serial_number=f"SN-00{index + 1}")
            run = TestRun.objects.create(test=self.test, device_run=serial)
            SignalTrace.objects.create(test_run=run, signal_definition=self.signal, samples=[1, 2, 3, 4])
            self.runs.append(run)
        TestRun.objects.create(test=self.other, device_run=self.runs[0].device_run)
        algorithm, _ = Algorithm.objects.get_or_create(key="lstm_ae", defaults={"name": "LSTM Autoencoder"})
        version = ModelVersion.objects.create(
            algorithm=algorithm, version=1, architecture_params={"hidden_size": 2, "num_layers": 1, "dropout": 0},
            input_spec={"features": ["current_a"], "sample_rate_hz": 1000},
            preprocessing={"schema_version": 1, "steps": [{"type": "window", "size": 2, "tail": "drop"}]},
        )
        section = TestSection.objects.create(test=self.test, name="Start", position=0, start_sample=0, end_sample=4)
        self.config = SectionModelConfig.objects.create(
            section=section, model_version=version, name="Current", threshold=2.5, critical_threshold=2.5,
            stride=1, batch_size=2, inference_params={"reconstruction_repeats": 2},
        )
        SectionModelInput.objects.create(config=self.config, feature_name="current_a", signal=self.signal)
        self.runtime = SimpleNamespace(algorithm_key="lstm_ae", features=("current_a",), predict=self.predict)
        self.url = reverse("analysis-job-list")
        self.client.force_authenticate(self.admin)

    @staticmethod
    def predict(data, *, reconstruction_repeats):
        return SimpleNamespace(scores=torch.tensor(data, dtype=torch.float64).square().mean(dim=(1, 2)), reconstruction_repeats=reconstruction_repeats)

    def create_job(self, test=None):
        response = self.client.post(self.url, {
            "batch": str(self.batch.pk), "tests": [str(test)] if test else [str(self.test.pk), str(self.other.pk)],
            "generate_images": False,
        }, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        self.assertEqual(response.data["status"], "queued")
        return AnalysisJob.objects.get(pk=response.data["id"])

    def execute(self):
        with patch("algorithms.services.inference.load_model", return_value=self.runtime) as load:
            self.assertTrue(process_next_job())
        return load

    def grant(self, *permissions):
        for permission in permissions:
            app, code = permission.split(".", 1)
            self.reader.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))
        self.reader = get_user_model().objects.get(pk=self.reader.pk)
        self.client.force_authenticate(self.reader)

    @override_settings(ANALYSIS_BATCH_WORKERS=1)
    def test_post_only_queues_then_worker_batches_serials_and_persists_linked_results(self):
        SignalTrace.objects.filter(test_run=self.runs[1]).update(samples=[5, 6, 7, 8])
        self.config.batch_size = 4
        self.config.save(update_fields=["batch_size"])
        with patch("algorithms.services.inference.load_model") as load:
            job = self.create_job()
        load.assert_not_called()
        self.assertEqual(AnalysisRun.objects.count(), 0)
        self.assertEqual(job.items.count(), 4)
        self.assertFalse(job.generate_images)
        with patch("algorithms.analysis_jobs.images.save_analysis_image") as render, patch.object(
            self.runtime, "predict", wraps=self.predict,
        ) as predict:
            self.execute().assert_called_once()
        render.assert_not_called()
        self.assertEqual(
            [[window[0][0] for window in call.args[0]] for call in predict.call_args_list],
            [[1, 2, 3, 5], [6, 7]],
        )
        detail = self.client.get(reverse("analysis-job-detail", args=[job.pk]))
        self.assertEqual((detail.data["status"], detail.data["completed_count"], detail.data["total_count"]), ("completed", 4, 4))
        self.assertEqual(detail.data["batch"], str(self.batch.pk))
        self.assertEqual((detail.data["failed_count"], detail.data["skipped_count"]), (0, 2))
        self.assertNotIn("all_tests", detail.data)
        self.assertEqual([test["id"] for test in detail.data["tests"]], [str(self.test.pk), str(self.other.pk)])
        self.assertEqual(AnalysisRun.objects.count(), 2)
        self.assertTrue(all(run.job_task_id for run in AnalysisRun.objects.all()))
        self.assertEqual(WindowResult.objects.count(), 6)
        for run, expected in zip(self.runs, ([2.5, 6.5, 12.5], [30.5, 42.5, 56.5]), strict=True):
            analysis = AnalysisRun.objects.get(test_run=run)
            self.assertEqual(list(analysis.windows.values_list("score", flat=True)), expected)
        self.assertIn("no-store", detail["Cache-Control"])

    def test_queued_job_uses_worker_limit_at_execution(self):
        with override_settings(ANALYSIS_BATCH_WORKERS=1):
            job = self.create_job()
        with override_settings(ANALYSIS_BATCH_WORKERS=3), patch("algorithms.analysis_jobs.jobs.execute_analysis_plan") as execute:
            self.assertTrue(process_next_job())
        execute.assert_called_once()
        self.assertEqual(execute.call_args.kwargs["max_workers"], 3)
        job.refresh_from_db()
        self.assertEqual(job.status, "completed")

    def image_job(self, **options):
        response = self.client.post(self.url, {
            "batch": str(self.batch.pk), "tests": [str(self.test.pk)], **options,
        }, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        self.assertEqual(response.data["generate_images"], options.get("generate_images", True))
        self.assertEqual(response.data["generate_normal_images"], options.get("generate_normal_images", False))
        def predict(data, *, reconstruction_repeats):
            inputs = torch.tensor(data, dtype=torch.float64)
            return SimpleNamespace(scores=inputs.square().mean(dim=(1, 2)), reconstruction=torch.zeros_like(inputs),
                                   reconstruction_repeats=reconstruction_repeats)
        self.runtime.predict = predict
        return AnalysisJob.objects.get(pk=response.data["id"])

    def test_optional_images_use_original_inference_and_are_private_job_scoped_downloads(self):
        from algorithms.analysis_jobs.images import save_analysis_image
        from algorithms.services.signal_data import SignalData
        unrelated = SignalDefinition.objects.create(test=self.test, name="humidity_pct")
        SignalTrace.objects.create(test_run=self.runs[0], signal_definition=unrelated, samples=[90, 90, 90, 90])
        job = self.image_job()
        with patch.object(SignalData, "load", wraps=SignalData.load) as read, \
                patch("algorithms.analysis_jobs.images.save_analysis_image", wraps=save_analysis_image) as render:
            self.execute().assert_called_once()
        read.assert_called_once()
        self.assertEqual(render.call_count, 2)
        for call in render.call_args_list:
            self.assertEqual(call.args[2].features, ("current_a",))
        analyses = list(AnalysisRun.objects.all())
        self.assertEqual(len(analyses), 2)
        self.assertTrue(all(run.status == "succeeded" and run.image and not run.image_error for run in analyses))
        self.assertEqual(WindowResult.objects.count(), 6)
        analysis = analyses[0]
        self.assertTrue(Path(analysis.image.path).is_file())
        image_url = reverse("analysis-job-image", args=[job.pk])
        with patch("algorithms.services.inference.load_model", side_effect=AssertionError("No re-inference")):
            response = self.client.get(image_url, {"analysis": analysis.pk, "download": "1"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "image/png")
            self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertIn("attachment", response["Content-Disposition"])
            self.assertIn("no-store", response["Cache-Control"])
        summary = self.client.get(reverse("analysis-job-serials", args=[job.pk])).data["results"]
        self.assertTrue(all(len(row["images"]) == 1 and row["images_requested"] for row in summary))
        self.assertNotIn("analysis-images", str(summary))
        other = self.create_job(self.test.pk)
        self.assertEqual(self.client.get(reverse("analysis-job-image", args=[other.pk]), {"analysis": analysis.pk}).status_code, 404)
        self.assertEqual(self.client.get(image_url, {"analysis": "bad"}).status_code, 400)
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.get(image_url, {"analysis": analysis.pk}).status_code, 403)
        self.grant("algorithms.view_analysisjob", "devices.view_measurementbatch", "algorithms.view_analysisjobtask")
        self.assertEqual(self.client.get(image_url, {"analysis": analysis.pk}).status_code, 403)
        self.grant("algorithms.view_analysisrun", "algorithms.view_windowresult", "devices.view_testrun", "devices.view_signaltrace")
        allowed = self.client.get(image_url, {"analysis": analysis.pk})
        self.assertEqual(allowed.status_code, 200)
        allowed.close()
        self.client.force_authenticate(self.admin)
        analysis.image.storage.delete(analysis.image.name)
        self.assertEqual(self.client.get(image_url, {"analysis": analysis.pk}).status_code, 404)

    def test_dashboard_lists_only_images_of_sections_with_saved_anomalies(self):
        SignalTrace.objects.filter(test_run=self.runs[1]).update(samples=[0, 0, 0, 0])
        job = self.image_job(generate_normal_images=True)
        self.execute()
        self.assertEqual(AnalysisRun.objects.exclude(image="").count(), 2)
        # The saved scores decide visibility even after the current configuration changes.
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100)
        with patch("algorithms.services.inference.load_model", side_effect=AssertionError("No re-inference")):
            response = self.client.get(reverse("analysis-job-serials", args=[job.pk]))
        self.assertEqual(response.status_code, 200)
        rows = {row["serial_number"]: row for row in response.data["results"]}
        self.assertEqual(len(rows["SN-001"]["images"]), 1)
        self.assertEqual(rows["SN-002"]["images"], [])
        self.assertTrue(rows["SN-002"]["images_requested"])

    def test_image_selection_skips_rendering_unselected_sections_and_hides_normal_rows(self):
        SignalTrace.objects.filter(test_run=self.runs[1]).update(samples=[0, 0, 0, 0])
        for options, expected_run in (
            ({}, self.runs[0]),
            ({"generate_images": False, "generate_normal_images": True}, self.runs[1]),
        ):
            with self.subTest(options=options):
                job = self.image_job(**options)
                with patch("algorithms.analysis_jobs.images.save_analysis_image") as render:
                    self.execute()
                render.assert_called_once()
                self.assertEqual(render.call_args.args[0].test_run_id, expected_run.pk)
                for endpoint in ("analysis-job-serials", "analysis-job-items"):
                    response = self.client.get(reverse(endpoint, args=[job.pk]), {"decision": "needs_review"})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.data["count"], 1)
                    self.assertEqual(response.data["results"][0]["serial_number"], "SN-001")
                self.assertEqual(job.items.filter(analysis__status="succeeded").count(), 2)

    def test_image_failure_is_visible_without_losing_analysis_results(self):
        job = self.image_job()
        with patch("algorithms.analysis_jobs.images.save_analysis_image", side_effect=OSError("Private storage path")), \
                self.assertLogs("algorithms.services.inference", level="ERROR"):
            self.execute()
        self.assertEqual(AnalysisRun.objects.filter(status="succeeded", image_error=True, image="").count(), 2)
        self.assertEqual(WindowResult.objects.count(), 6)
        job.refresh_from_db()
        self.assertEqual(job.status, "completed")
        summary = self.client.get(reverse("analysis-job-serials", args=[job.pk])).data["results"]
        self.assertTrue(all(row["image_failures"] == 1 and row["images"] == [] for row in summary))
        self.assertNotIn("Private storage path", str(summary))

    def test_failed_result_commit_removes_new_images(self):
        self.image_job()
        with patch("algorithms.services.inference.WindowResult.objects.bulk_create", side_effect=RuntimeError("Commit failed")):
            self.execute()
        self.assertEqual(AnalysisRun.objects.filter(status="failed", image="").count(), 2)
        self.assertEqual(WindowResult.objects.count(), 0)
        self.assertEqual(list(Path(self.media_root).rglob("*.png")), [])

    def test_selected_test_and_available_choices_are_scoped_to_batch_device(self):
        job = self.create_job(self.test.pk)
        self.assertEqual(job.test_selections.get().test_name, "Current test")
        self.assertEqual(job.items.count(), 2)
        self.assertEqual(set(job.items.values_list("test_id", flat=True)), {self.test.pk})
        foreign_device = DeviceType.objects.create(name="Foreign device")
        TestDefinition.objects.create(name="Foreign test", device_type=foreign_device, sample_rate_hz=1000)
        choices = self.client.get(reverse("analysis-job-options"), {"batch": self.batch.pk})
        self.assertEqual([test["name"] for test in choices.data["tests"]], ["Current test", "Other test"])
        self.assertEqual(self.client.get(reverse("analysis-job-options")).status_code, 400)

    def test_multiple_selected_tests_create_one_plan_and_preserve_the_selection(self):
        TestDefinition.objects.create(name="Not selected", device_type=self.device, sample_rate_hz=1000)
        selected = [str(self.other.pk), str(self.test.pk)]
        response = self.client.post(self.url, {"batch": str(self.batch.pk), "tests": selected}, format="json")
        self.assertEqual(response.status_code, 202, response.data)
        saved_tests = [{"id": str(self.test.pk), "name": "Current test"}, {"id": str(self.other.pk), "name": "Other test"}]
        self.assertEqual(response.data["tests"], saved_tests)
        job = AnalysisJob.objects.get(pk=response.data["id"])
        self.assertCountEqual(job.items.values_list("test_id", "status"), [
            (self.test.pk, "pending"), (self.test.pk, "pending"),
            (self.other.pk, "unconfigured"), (self.other.pk, "missing_test"),
        ])
        TestDefinition.objects.filter(pk=self.other.pk).update(name="Renamed")
        detail = self.client.get(reverse("analysis-job-detail", args=[job.pk]))
        self.assertEqual(detail.data["tests"], saved_tests)

    def test_repeated_click_is_rejected_without_duplicate_plans(self):
        job = self.create_job()
        duplicate = self.client.post(self.url, {"batch": str(self.batch.pk), "tests": [str(self.test.pk)]}, format="json")
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.data["job_id"], str(job.pk))
        self.assertEqual((AnalysisJob.objects.count(), AnalysisJobTask.objects.count()), (1, 4))
        self.execute()
        self.create_job()
        self.assertEqual(AnalysisJob.objects.count(), 2)

    def test_selected_device_runs_from_different_batches_keep_reports_separate(self):
        first = self.runs[0].device_run
        other_batch = MeasurementBatch.objects.create(recorded_by=self.admin)
        second = DeviceRun.objects.create(batch=other_batch, device_type=self.device, serial_number=first.serial_number)
        other_run = TestRun.objects.create(device_run=second, test=self.test)
        SignalTrace.objects.create(test_run=other_run, signal_definition=self.signal, samples=[5, 6, 7, 8])
        job = create_analysis_job([first.pk, second.pk], [self.test.pk], self.admin)
        with self.assertRaises(AnalysisAlreadyRunning) as overlap:
            create_analysis_job([second.pk], [self.test.pk], self.admin)
        self.assertEqual(overlap.exception.job_id, job.pk)

        self.execute()
        self.assertCountEqual(AnalysisRun.objects.values_list("test_run_id", flat=True), [self.runs[0].pk, other_run.pk])
        report_url = reverse("analysis-job-report", args=[job.pk])
        for device, run in ((first, self.runs[0]), (second, other_run)):
            report = self.client.get(report_url, {"device_run": device.pk})
            self.assertEqual(report.status_code, 200)
            self.assertEqual(report.data["tests"][0]["test_run"], str(run.pk))
            self.assertEqual(self.client.get(self.url, {"batch": device.batch_id}).data["count"], 0)

    def test_simultaneous_requests_for_the_same_devices_queue_once(self):
        device_id = self.runs[0].device_run_id

        def enqueue():
            try:
                return create_analysis_job([device_id], [self.test.pk], self.admin).pk
            except AnalysisAlreadyRunning as error:
                return error.job_id
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            job_ids = list(executor.map(lambda _: enqueue(), range(2)))
        self.assertEqual(job_ids[0], job_ids[1])
        self.assertEqual(AnalysisJob.objects.count(), 1)

    def test_individual_failures_and_skips_are_never_classified_normal(self):
        SignalTrace.objects.filter(test_run=self.runs[1]).delete()
        job = self.create_job()
        self.execute()
        url = reverse("analysis-job-items", args=[job.pk])
        all_items = self.client.get(url).data["results"]
        self.assertEqual([item["decision"] for item in all_items].count("anomaly"), 1)
        self.assertEqual([item["decision"] for item in all_items].count("unassessed"), 3)
        self.assertEqual(self.client.get(url, {"decision": "normal"}).data["count"], 0)
        self.assertEqual(self.client.get(url, {"decision": "unassessed"}).data["count"], 3)
        self.assertEqual(self.client.get(url, {"search": "sn-002"}).data["count"], 2)
        failed = next(item for item in all_items if item["status"] == "failed")
        self.assertIsNotNone(failed["analysis_id"])
        self.assertEqual(failed["window_count"], 0)
        self.assertNotIn("settings_snapshot", failed)

    def test_paginated_items_expose_saved_thresholds_and_no_private_metadata(self):
        job = self.create_job()
        self.execute()
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100)
        url = reverse("analysis-job-items", args=[job.pk])
        first = self.client.get(url, {"page_size": 2})
        second = self.client.get(url, {"page_size": 2, "page": 2})
        self.assertEqual((first.data["count"], len(first.data["results"]), len(second.data["results"])), (4, 2, 2))
        analyzed = self.client.get(url, {"decision": "anomaly"}).data["results"]
        self.assertTrue(all(item["threshold"] == 2.5 and item["anomaly_count"] == 2 for item in analyzed))
        self.assertEqual(self.client.get(url, {"decision": "bad"}).status_code, 400)

    def test_history_reads_and_page_reopening_never_start_or_repeat_execution(self):
        job = self.create_job()
        with patch("algorithms.analysis_jobs.jobs.execute_analysis_plan") as execute:
            for url in (reverse("analysis-job-detail", args=[job.pk]), reverse("analysis-job-items", args=[job.pk])):
                self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.get(self.url, {"batch": self.batch.pk}).data["count"], 1)
            execute.assert_not_called()
        self.assertEqual(self.client.get(self.url).status_code, 400)
        self.assertEqual(self.client.get(self.url, {"batch": uuid4()}).data["count"], 0)
        self.assertEqual(AnalysisRun.objects.count(), 0)

    def test_two_coordinators_cannot_claim_the_same_job(self):
        self.create_job(self.test.pk)

        def process():
            try:
                return process_next_job()
            finally:
                connections.close_all()

        with patch("algorithms.services.inference.load_model", return_value=self.runtime) as load, ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: process(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(AnalysisRun.objects.count(), 2)
        load.assert_called_once()

    def test_stale_running_job_is_interrupted_without_replaying_completed_work(self):
        job = self.create_job(self.test.pk)
        self.execute()
        task = job.items.first()
        AnalysisJob.objects.filter(pk=job.pk).update(status="running", heartbeat_at=timezone.now() - timedelta(minutes=10))
        AnalysisJobTask.objects.filter(pk=task.pk).update(status="running")
        AnalysisRun.objects.filter(job_task=task).update(status="running", finished_at=None)
        with patch("algorithms.services.inference.load_model") as load:
            interrupt_stale_jobs()
            self.assertFalse(process_next_job())
        load.assert_not_called()
        job.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual((job.status, task.status), ("interrupted", "interrupted"))
        self.assertEqual(AnalysisRun.objects.count(), 2)
        self.assertEqual(job.items.filter(status="succeeded").count(), 1)

    def test_fatal_coordinator_failure_finishes_job_without_exposing_diagnostics(self):
        job = self.create_job()
        with patch("algorithms.analysis_jobs.jobs.execute_analysis_plan", side_effect=RuntimeError("Private /models/weights.bin")), self.assertLogs("algorithms.analysis_jobs.jobs", level="ERROR"):
            self.assertTrue(process_next_job())
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        items = self.client.get(reverse("analysis-job-items", args=[job.pk]))
        self.assertNotIn("Private", str(items.data))
        self.assertEqual(job.items.filter(status="interrupted").count(), 2)

    def test_recovery_reconciles_results_committed_before_the_task_status_update(self):
        job = self.create_job(self.test.pk)
        self.execute()
        job.items.update(status="running")
        AnalysisJob.objects.filter(pk=job.pk).update(status="running", heartbeat_at=timezone.now() - timedelta(minutes=10))
        interrupt_stale_jobs()
        self.assertEqual(job.items.filter(status="succeeded").count(), 2)
        self.assertEqual(AnalysisRun.objects.count(), 2)

    def test_task_completion_cannot_overwrite_concurrent_stale_recovery(self):
        def complete_task(item, *, on_item_finished, **_):
            on_item_finished(replace(item, status="failed", error_message="Stale task error."))

        self.assert_stale_recovery_preserves_task(complete_task)

    def test_task_start_cannot_overwrite_concurrent_stale_recovery(self):
        def start_task(item, *, cancel_event, **_):
            _begin_task(0, item, lambda *_: None, cancel_event)

        self.assert_stale_recovery_preserves_task(start_task)

    def assert_stale_recovery_preserves_task(self, write_task):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks and pg_blocking_pids.")
        job = self.create_job(self.test.pk)
        task = job.items.order_by("position").first()
        coordinator_pid = Queue()
        write = Event()

        def execute(items, **callbacks):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                coordinator_pid.put(cursor.fetchone()[0])
            if not write.wait(timeout=15):
                raise TimeoutError("Stale recovery did not reach the task write.")
            write_task(items[0], **callbacks)

        def process():
            try:
                return process_next_job()
            finally:
                connections.close_all()

        with patch("algorithms.analysis_jobs.jobs.execute_analysis_plan", side_effect=execute), \
                ThreadPoolExecutor(max_workers=1) as executor:
            old_worker = executor.submit(process)
            pid = coordinator_pid.get(timeout=15)
            AnalysisJob.objects.filter(pk=job.pk).update(heartbeat_at=timezone.now() - timedelta(minutes=10))
            with transaction.atomic(), connection.cursor() as cursor:
                interrupt_stale_jobs()
                task.refresh_from_db()
                recovered = (task.status, task.error_message)
                self.assertEqual(task.status, "interrupted")
                write.set()
                # Do not commit until the old worker's statement is actually blocked.
                deadline = monotonic() + 10
                while True:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if monotonic() >= deadline:
                        self.fail("The stale coordinator did not wait on the recovery transaction.")
                    sleep(0.01)
            self.assertTrue(old_worker.result(timeout=15))

        job.refresh_from_db()
        task.refresh_from_db()
        self.assertEqual(job.status, "interrupted")
        self.assertEqual((task.status, task.error_message), recovered)
        self.assertFalse(AnalysisRun.objects.filter(job_task=task).exists())

    def test_normal_filter_includes_successful_normal_tests_but_not_skips(self):
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100)
        job = self.create_job()
        self.execute()
        normal = self.client.get(reverse("analysis-job-items", args=[job.pk]), {"decision": "normal"})
        self.assertEqual(normal.data["count"], 2)
        self.assertTrue(all(item["status"] == "succeeded" and item["decision"] == "normal" for item in normal.data["results"]))

    def test_snapshot_preserves_long_test_names_without_truncating(self):
        name = "Physical measurement " * 20
        TestDefinition.objects.filter(pk=self.test.pk).update(name=name)
        job = self.create_job(self.test.pk)
        self.assertEqual(job.test_selections.get().test_name, name)
        rows = self.client.get(reverse("analysis-job-items", args=[job.pk])).data["results"]
        self.assertEqual({row["test_name"] for row in rows}, {name})

    def test_permissions_readonly_history_and_authentication(self):
        job = self.create_job()
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url, {"batch": self.batch.pk}).status_code, 403)
        self.grant("algorithms.view_analysisjob", "devices.view_measurementbatch")
        self.assertEqual(self.client.get(self.url, {"batch": self.batch.pk}).status_code, 200)
        self.assertEqual(self.client.get(reverse("analysis-job-items", args=[job.pk])).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"batch": str(self.batch.pk)}, format="json").status_code, 403)
        self.grant("algorithms.view_analysisjobtask")
        self.assertEqual(self.client.get(reverse("analysis-job-items", args=[job.pk])).status_code, 200)

    def test_invalid_post_fields_selection_and_missing_ids_are_rejected(self):
        for data in ({}, {"batch": str(self.batch.pk)}, {"batch": "bad"}, {"batch": str(uuid4())},
                     {"batch": str(self.batch.pk), "threshold": 0}, {"batch": str(self.batch.pk), "max_workers": 100}):
            self.assertEqual(self.client.post(self.url, data, format="json").status_code, 400)
        foreign_device = DeviceType.objects.create(name="Foreign")
        test = TestDefinition.objects.create(name="Foreign", device_type=foreign_device, sample_rate_hz=1000)
        for selected in (None, [], ["not-a-uuid"], [str(uuid4())], [str(self.test.pk), str(test.pk)]):
            with self.subTest(selected=selected):
                response = self.client.post(self.url, {"batch": str(self.batch.pk), "tests": selected}, format="json")
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("tests", response.data)
        self.assertEqual(AnalysisJob.objects.count(), 0)

    def test_session_post_requires_csrf_and_history_is_readonly(self):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.admin)
        payload = {"batch": str(self.batch.pk), "tests": [str(self.test.pk)]}
        self.assertEqual(client.post(self.url, payload, format="json").status_code, 403)
        client.get(reverse("auth-csrf"))
        response = client.post(self.url, payload, format="json", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value)
        self.assertEqual(response.status_code, 202)
        detail = reverse("analysis-job-detail", args=[response.data["id"]])
        for method in (self.client.patch, self.client.delete):
            self.assertEqual(method(detail, {}, format="json").status_code, 405)

    def test_database_failure_returns_service_unavailable(self):
        with patch("algorithms.api.analysis_job_views.create_batch_job", side_effect=DatabaseError("Private connection diagnostic")), self.assertLogs("algorithms.api.analysis_job_views", level="ERROR"):
            response = self.client.post(self.url, {"batch": str(self.batch.pk), "tests": [str(self.test.pk)]}, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("Private", str(response.data))

    def test_serial_summary_counts_whole_serials_and_filters_without_hiding_missing_work(self):
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100)
        job = self.create_job()
        self.execute()
        url = reverse("analysis-job-serials", args=[job.pk])
        response = self.client.get(url, {"page_size": 1})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["summary"], {"total": 2, "anomaly": 0, "normal": 0, "unassessed": 2})
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual((response.data["results"][0]["evaluated_tests"], response.data["results"][0]["test_count"]), (1, 2))
        self.assertEqual(response.data["results"][0]["tests"][0]["name"], "Current test")
        self.assertTrue(response.data["results"][0]["has_unassessed"])
        self.assertEqual(self.client.get(url, {"decision": "normal"}).data["count"], 0)
        self.assertEqual(self.client.get(url, {"search": "sn-002"}).data["count"], 1)
        self.assertEqual(self.client.get(url, {"search": "Current test"}).data["count"], 2)
        self.assertEqual(self.client.get(url, {"search": "Start"}).data["count"], 2)
        self.assertEqual(self.client.get(url, {"test": self.test.pk, "sort": "severity"}).data["count"], 2)
        selected = self.create_job(self.test.pk)
        self.execute()
        response = self.client.get(reverse("analysis-job-serials", args=[selected.pk]))
        self.assertEqual(response.data["summary"], {"total": 2, "anomaly": 0, "normal": 2, "unassessed": 0})

    def test_serial_report_can_return_all_matching_rows_above_the_page_limit(self):
        DeviceRun.objects.bulk_create([
            DeviceRun(batch=self.batch, device_type=self.device, serial_number=f"SN-{index:03d}")
            for index in range(100, 203)
        ])
        job = self.create_job(self.test.pk)
        url = reverse("analysis-job-serials", args=[job.pk])
        paginated = self.client.get(url, {"page_size": 100}).data
        self.assertEqual(len(paginated["results"]), 100)
        report = self.client.get(url, {"all_rows": True, "page_size": 1}).data
        serials = [row["serial_number"] for row in report["results"]]
        self.assertEqual(report["count"], 105)
        self.assertEqual(serials, ["SN-001", "SN-002", *(f"SN-{index:03d}" for index in range(100, 203))])
        self.assertIsNone(report["next"])
        filtered = self.client.get(url, {"all_rows": True, "search": "SN-20"}).data
        self.assertEqual(filtered["count"], 3)
        self.assertEqual(filtered["summary"]["total"], 105)

    def test_serials_sort_by_distinct_anomalous_sections_before_pagination(self):
        SignalTrace.objects.filter(test_run=self.runs[0]).update(samples=[0, 0, 0, 12])
        SignalTrace.objects.filter(test_run=self.runs[1]).update(samples=[6, 6, 6, 6])
        second = TestSection.objects.create(
            test=self.test, name="End", position=1, start_sample=0, end_sample=3,
        )
        for section, name, threshold in (
            (self.config.section, "Alternate A", 50),
            (self.config.section, "Alternate B", 50),
            (second, "Current", 20),
        ):
            config = SectionModelConfig.objects.create(
                section=section, name=name, model_version=self.config.model_version,
                threshold=threshold, critical_threshold=threshold,
                stride=1, batch_size=2, inference_params=self.config.inference_params,
            )
            SectionModelInput.objects.create(config=config, feature_name="current_a", signal=self.signal)

        job = self.create_job(self.test.pk)
        self.execute()
        url = reverse("analysis-job-serials", args=[job.pk])
        default = self.client.get(url).data["results"]
        self.assertEqual([row["serial_number"] for row in default], ["SN-001", "SN-002"])
        self.assertEqual([row["tests"][0]["anomalous_sections"] for row in default], [1, 2])
        for page, serial in ((1, "SN-002"), (2, "SN-001")):
            response = self.client.get(url, {"sort": "anomalous_sections", "page_size": 1, "page": page})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["count"], 2)
            self.assertEqual([row["serial_number"] for row in response.data["results"]], [serial])
        by_tests = self.client.get(url, {"sort": "severity"}).data["results"]
        self.assertEqual([row["serial_number"] for row in by_tests], ["SN-001", "SN-002"])

    def test_report_uses_saved_bindings_bounds_thresholds_and_all_anomaly_intervals(self):
        unrelated = SignalDefinition.objects.create(test=self.test, name="humidity_pct")
        SignalTrace.objects.create(test_run=self.runs[0], signal_definition=unrelated, samples=[90, 90, 90, 90])
        job = self.create_job()
        self.execute()
        SectionModelConfig.objects.filter(pk=self.config.pk).update(name="New config", threshold=100, critical_threshold=100)
        TestSection.objects.filter(pk=self.config.section_id).update(name="New section")
        TestDefinition.objects.filter(pk=self.test.pk).update(name="New test")
        self.config.inputs.all().delete()
        DeviceRun.objects.filter(pk=self.runs[0].device_run_id).update(serial_number="Renamed")
        with patch("algorithms.services.inference.load_model") as load:
            response = self.client.get(reverse("analysis-job-report", args=[job.pk]), {"device_run": self.runs[0].device_run_id})
        load.assert_not_called()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["serial_number"], "Renamed")
        test, unconfigured = response.data["tests"]
        self.assertEqual(test["test_name"], "Current test")
        self.assertEqual(len(test["signals"]), 1)
        trace = SignalTrace.objects.get(test_run=self.runs[0], signal_definition=self.signal)
        self.assertEqual(test["signals"][0]["id"], str(self.signal.pk))
        self.assertEqual(test["signals"][0]["trace_id"], str(trace.pk))
        self.assertEqual(test["signals"][0]["points"], [[0, 1], [0.001, 2], [0.002, 3], [0.003, 4]])
        section = test["sections"][0]
        self.assertEqual((section["name"], section["config_name"]), ("Start", "Current"))
        self.assertEqual((section["threshold"], section["start_time_s"], section["end_time_s"]), (2.5, 0, 0.004))
        self.assertEqual((section["window_count"], section["anomaly_count"], section["max_score"]), (3, 2, 12.5))
        self.assertEqual(section["anomaly_ranges"], [[0.001, 0.004]])
        self.assertEqual(unconfigured["sections"][0]["decision"], "unassessed")
        self.assertEqual(unconfigured["signals"], [])
        self.assertNotIn("weights", str(response.data))
        self.assertNotIn("settings_snapshot", str(response.data))
        serials_url = reverse("analysis-job-serials", args=[job.pk])
        serials = self.client.get(serials_url, {"search": "Renamed"}).data
        self.assertEqual(serials["summary"]["anomaly"], 2)
        self.assertEqual([row["serial_number"] for row in serials["results"]], ["Renamed"])
        self.assertEqual(self.client.get(serials_url, {"search": "Start"}).data["count"], 2)

    def test_report_separates_warning_and_critical_ranges_using_saved_thresholds(self):
        SectionModelConfig.objects.filter(pk=self.config.pk).update(critical_threshold=6.5)
        job = self.create_job(self.test.pk)
        self.execute()
        SectionModelConfig.objects.filter(pk=self.config.pk).update(critical_threshold=100)
        response = self.client.get(reverse("analysis-job-report", args=[job.pk]), {"device_run": self.runs[0].device_run_id})
        section = response.data["tests"][0]["sections"][0]
        self.assertEqual((section["threshold"], section["critical_threshold"]), (2.5, 6.5))
        self.assertEqual(section["warning_ranges"], [[0.001, 0.003]])
        self.assertEqual(section["critical_ranges"], [[0.002, 0.004]])
        self.assertEqual(section["anomaly_ranges"], [[0.001, 0.004]])

    def test_report_requires_raw_signal_and_window_permissions_and_scopes_serial_to_job(self):
        job = self.create_job(self.test.pk)
        self.execute()
        url = reverse("analysis-job-report", args=[job.pk])
        self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.get(url, {"device_run": "bad"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"device_run": uuid4()}).status_code, 404)
        self.grant("devices.view_measurementbatch", "algorithms.view_analysisjob", "algorithms.view_analysisjobtask")
        self.assertEqual(self.client.get(url, {"device_run": self.runs[0].device_run_id}).status_code, 403)
        self.grant("algorithms.view_analysisrun", "algorithms.view_windowresult", "devices.view_testrun", "devices.view_signaltrace")
        self.assertEqual(self.client.get(url, {"device_run": self.runs[0].device_run_id}).status_code, 200)

    def test_pdf_download_uses_saved_results_without_inference_samples_or_persistence(self):
        SectionModelConfig.objects.filter(pk=self.config.pk).update(critical_threshold=6.5)
        job = self.create_job()
        self.execute()
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100)
        self.config.inputs.all().delete()
        DeviceRun.objects.filter(pk=self.runs[0].device_run_id).update(serial_number="Renamed")
        files = set(Path(self.media_root).rglob("*"))
        counts = AnalysisRun.objects.count(), WindowResult.objects.count(), AnalysisJobTask.objects.count()
        url = reverse("analysis-job-pdf", args=[job.pk])
        with patch("algorithms.services.inference.load_model") as load, \
             patch("algorithms.services.signal_data.SignalData.load") as samples, \
             patch("django.core.files.storage.default_storage.save", side_effect=AssertionError("PDF must not be stored")):
            for _ in range(2):
                response = self.client.get(url, {"device_run": self.runs[0].device_run_id},
                                           HTTP_ACCEPT="application/pdf, application/json")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertIn('attachment; filename="Renamed-anomaly-report.pdf"', response["Content-Disposition"])
                self.assertIn("no-store", response["Cache-Control"])
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
                response.close()
                text = "\n".join(page.extract_text() for page in reader.pages)
                for expected in ("Renamed", "Current test", "Other test", "current_a", "Start / Current",
                                 "2 / 3", "12.5", "6.5", "Warning", "Critical", "0.001", "0.004", "No model"):
                    self.assertIn(expected, text)
                for unwanted in ("SN-002", "SN-001", str(job.pk), str(self.config.pk), "weights", "Tehran"):
                    self.assertNotIn(unwanted, text)
            load.assert_not_called()
            samples.assert_not_called()
        self.assertEqual(files, set(Path(self.media_root).rglob("*")))
        self.assertEqual(counts, (AnalysisRun.objects.count(), WindowResult.objects.count(), AnalysisJobTask.objects.count()))

    def test_pdf_requires_report_permissions_validates_serial_and_allows_readonly_download(self):
        job = self.create_job(self.test.pk)
        self.execute()
        url = reverse("analysis-job-pdf", args=[job.pk])
        query = {"device_run": self.runs[0].device_run_id}
        self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.get(url, {"device_run": "bad"}).status_code, 400)
        foreign_batch = MeasurementBatch.objects.create(recorded_by=self.admin)
        foreign_serial = DeviceRun.objects.create(batch=foreign_batch, device_type=self.device, serial_number="Foreign")
        self.assertEqual(self.client.get(url, {"device_run": foreign_serial.pk}).status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(url, query).status_code, 403)
        self.grant("devices.view_measurementbatch", "algorithms.view_analysisjob", "algorithms.view_analysisjobtask")
        self.assertEqual(self.client.get(url, query).status_code, 403)
        self.grant("algorithms.view_analysisrun", "algorithms.view_windowresult", "devices.view_testrun", "devices.view_signaltrace")
        response = self.client.get(url, query)
        self.assertEqual(response.status_code, 200)
        response.close()

    def test_pdf_embeds_only_this_serials_anomalous_saved_images_and_handles_missing_files(self):
        job = self.image_job()
        self.execute()
        url = reverse("analysis-job-pdf", args=[job.pk])
        query = {"device_run": self.runs[0].device_run_id}
        files = set(Path(self.media_root).rglob("*"))
        response = self.client.get(url, query)
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        self.assertEqual(sum(len(page.images) for page in reader.pages), 1)
        self.assertEqual(len(reader.pages), 2)
        self.assertEqual(files, set(Path(self.media_root).rglob("*")))
        analysis = AnalysisRun.objects.get(test_run=self.runs[0])
        analysis.image.storage.delete(analysis.image.name)
        response = self.client.get(url, query)
        self.assertEqual(response.status_code, 200)
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("Saved charts unavailable", text)
        self.assertIn("12.5", text)

    def test_pdf_marks_incomplete_analysis_and_does_not_mislabel_failed_or_normal_sections(self):
        job = self.create_job(self.test.pk)
        url = reverse("analysis-job-pdf", args=[job.pk])
        query = {"device_run": self.runs[0].device_run_id}
        response = self.client.get(url, query)
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("Partial report", text)
        self.assertIn("Not evaluated", text)
        self.assertIn("Pending", text)
        SignalTrace.objects.filter(test_run=self.runs[0]).update(samples=[])
        self.execute()
        response = self.client.get(url, query)
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("Failed", text)
        self.assertNotIn("Normal", text)
        WindowResult.objects.filter(analysis_run__test_run=self.runs[1]).update(status="normal")
        response = self.client.get(url, {"device_run": self.runs[1].device_run_id})
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        self.assertIn("Normal", "\n".join(page.extract_text() for page in reader.pages))
        self.assertEqual(sum(len(page.images) for page in reader.pages), 0)

    def test_pdf_paginates_all_anomaly_intervals_and_escapes_long_names(self):
        name = "Current & voltage <verification> with a long descriptive test name"
        TestDefinition.objects.filter(pk=self.test.pk).update(name=name)
        TestSection.objects.filter(pk=self.config.section_id).update(end_sample=400)
        SignalTrace.objects.filter(signal_definition=self.signal).update(samples=[1.0] * 400)
        job = self.create_job(self.test.pk)
        self.execute()
        analysis = AnalysisRun.objects.get(test_run=self.runs[0])
        analysis.windows.all().delete()
        WindowResult.objects.bulk_create([
            WindowResult(analysis_run=analysis, start_sample=index * 2, end_sample=index * 2 + 1,
                         score=3, status="anomaly") for index in range(200)
        ])
        response = self.client.get(reverse("analysis-job-pdf", args=[job.pk]), {"device_run": self.runs[0].device_run_id})
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        self.assertGreater(len(reader.pages), 1)
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn(name, text)
        self.assertIn("0.399", text)
        self.assertEqual(text.count("Critical"), 200)

    def test_report_missing_measurements_and_failed_execution_are_not_reported_as_normal(self):
        SignalTrace.objects.filter(test_run=self.runs[1]).update(samples=[])
        job = self.create_job(self.test.pk)
        self.execute()
        response = self.client.get(reverse("analysis-job-report", args=[job.pk]), {"device_run": self.runs[1].device_run_id})
        test = response.data["tests"][0]
        self.assertEqual(test["sections"][0]["decision"], "unassessed")
        self.assertEqual(test["signals"][0]["points"], [])
        self.assertTrue(test["signals"][0]["error_message"])

    def test_large_report_keeps_short_anomalies_while_bounding_chart_points(self):
        values = [0.01] * 5001
        values[2500] = 10
        SignalTrace.objects.filter(test_run=self.runs[0]).update(samples=values)
        TestSection.objects.filter(pk=self.config.section_id).update(end_sample=5001)
        SectionModelConfig.objects.filter(pk=self.config.pk).update(batch_size=500)
        # Keep the other serial's section valid as well.
        SignalTrace.objects.filter(test_run=self.runs[1]).update(samples=[0.01] * 5001)
        job = self.create_job(self.test.pk)
        self.execute()
        response = self.client.get(reverse("analysis-job-report", args=[job.pk]), {"device_run": self.runs[0].device_run_id})
        test = response.data["tests"][0]
        section = test["sections"][0]
        self.assertEqual((section["window_count"], section["anomaly_count"]), (5000, 2))
        self.assertEqual(section["anomaly_ranges"], [[2.499, 2.502]])
        self.assertIn([2.5, 10], test["signals"][0]["points"])

    def test_dashboard_counts_sections_once_when_multiple_models_evaluate_the_same_section(self):
        config = SectionModelConfig.objects.create(
            section=self.config.section, model_version=self.config.model_version, name="Comparison",
            threshold=2.5, critical_threshold=2.5, stride=1, batch_size=2, inference_params={"reconstruction_repeats": 2},
        )
        SectionModelInput.objects.create(config=config, feature_name="current_a", signal=self.signal)
        job = self.create_job(self.test.pk)
        self.execute()
        response = self.client.get(reverse("analysis-job-serials", args=[job.pk]), {"sort": "severity"})
        self.assertEqual(response.data["count"], 2)
        for serial in response.data["results"]:
            self.assertEqual((serial["evaluated_tests"], serial["test_count"]), (1, 1))
            self.assertEqual((serial["tests"][0]["anomalous_sections"], serial["tests"][0]["total_sections"]), (1, 1))

    def test_interrupted_worker_stops_without_overwriting_results_or_blocking_requeued_job(self):
        self.config.batch_size = 1
        self.config.save(update_fields=["batch_size"])
        job1 = self.image_job()
        entered = Event()
        release = Event()
        predict_calls = []

        def slow_then_fast(data, *, reconstruction_repeats):
            predict_calls.append(len(data))
            if not entered.is_set():
                entered.set()
                self.assertTrue(release.wait(timeout=15))
            inputs = torch.tensor(data, dtype=torch.float64)
            return SimpleNamespace(
                scores=inputs.square().mean(dim=(1, 2)),
                reconstruction=torch.zeros_like(inputs),
                reconstruction_repeats=reconstruction_repeats,
            )

        self.runtime.predict = slow_then_fast

        def run_old_worker():
            try:
                return process_next_job()
            finally:
                connections.close_all()

        with patch("algorithms.services.inference.load_model", return_value=self.runtime), ThreadPoolExecutor(max_workers=1) as executor:
            old_future = executor.submit(run_old_worker)
            self.assertTrue(entered.wait(timeout=15))

            # Expire job1's lease and interrupt it while old worker is still inside predict().
            AnalysisJob.objects.filter(pk=job1.pk).update(heartbeat_at=timezone.now() - timedelta(minutes=10))
            interrupt_stale_jobs()

            # Requeue and complete job2 with a fresh model version so it finishes while old worker is still blocked.
            second_version = ModelVersion.objects.create(
                algorithm=self.config.model_version.algorithm, version=2,
                architecture_params=self.config.model_version.architecture_params,
                input_spec=self.config.model_version.input_spec,
                preprocessing=self.config.model_version.preprocessing,
            )
            self.config.model_version = second_version
            self.config.save(update_fields=["model_version"])
            job2 = self.create_job(self.test.pk)
            self.assertTrue(process_next_job())
            release.set()
            self.assertTrue(old_future.result(timeout=15))

        job1.refresh_from_db()
        job2.refresh_from_db()
        self.assertEqual(job1.status, "interrupted")
        self.assertEqual(job2.status, "completed")
        self.assertEqual(list(job1.items.values_list("status", flat=True)), ["interrupted", "interrupted"])
        self.assertEqual(list(job2.items.values_list("status", flat=True)), ["succeeded", "succeeded"])

        job1_runs = AnalysisRun.objects.filter(job_task__job=job1)
        self.assertEqual(job1_runs.count(), 1)
        self.assertEqual(job1_runs.get().status, "failed")
        self.assertEqual(job1_runs.get().error_message, "Batch worker lease expired.")
        self.assertEqual(WindowResult.objects.filter(analysis_run__job_task__job=job1).count(), 0)
        self.assertEqual(list(Path(self.media_root).rglob("*.png")), [])

        job2_runs = AnalysisRun.objects.filter(job_task__job=job2)
        self.assertEqual(job2_runs.count(), 2)
        self.assertTrue(all(run.status == "succeeded" for run in job2_runs))
        self.assertEqual(WindowResult.objects.filter(analysis_run__job_task__job=job2).count(), 6)

    def test_begin_and_save_analysis_refuse_interrupted_job_and_clean_up_uncommitted_image(self):
        job = self.image_job()
        AnalysisJob.objects.filter(pk=job.pk).update(status="running", heartbeat_at=timezone.now())
        task1, task2 = list(job.items.order_by("position"))
        AnalysisJobTask.objects.filter(pk=task1.pk).update(status="running")
        analysis, prepared = begin_analysis(task1.test_run_id, task1.config_id, job_task_id=task1.pk)
        prepared.enable_plot()
        windows = list(prepared.iter_windows(None))
        prepared.record(windows, [10.0] * len(windows), [[[0.0]] * 2 for _ in windows])
        result = prepared.result()

        # Simulate lease expiry right before commit and before starting task2.
        AnalysisJob.objects.filter(pk=job.pk).update(heartbeat_at=timezone.now() - timedelta(minutes=10))
        interrupt_stale_jobs()

        with self.assertRaises(AnalysisLeaseLostError):
            save_analysis_result(analysis, result, prepared.plot)
        analysis.refresh_from_db()
        self.assertEqual(analysis.status, "failed")
        self.assertEqual(analysis.error_message, "Batch worker lease expired.")
        self.assertEqual(analysis.windows.count(), 0)
        self.assertFalse(analysis.image)
        self.assertEqual(list(Path(self.media_root).rglob("*.png")), [])

        with self.assertRaises(AnalysisLeaseLostError):
            begin_analysis(task2.test_run_id, task2.config_id, job_task_id=task2.pk)
        self.assertEqual(AnalysisRun.objects.count(), 1)

    def test_item_persistence_database_error_stops_workers_and_marks_job_failed(self):
        job = self.create_job(self.test.pk)
        original_filter = AnalysisJobTask.objects.filter

        def fail_task_save(*args, **kwargs):
            if "pk" in kwargs and "job_id" in kwargs:
                raise DatabaseError("Simulated dropped connection")
            return original_filter(*args, **kwargs)

        with patch("algorithms.services.inference.load_model", return_value=self.runtime), \
                patch.object(AnalysisJobTask.objects, "filter", side_effect=fail_task_save), \
                self.assertLogs("algorithms.analysis_jobs.jobs", level="ERROR"):
            self.assertTrue(process_next_job())

        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertIsNotNone(job.finished_at)

    def test_pdf_wraps_long_chart_headings_without_layout_error_or_splitting_chart_from_title(self):
        from PIL import Image as PILImage

        long_test = "Endurance & vibration thermal qualification " * 4
        long_section = "High-pressure ramp-up transient window " * 3
        long_config = "LSTM autoencoder multi-channel detector " * 3
        TestDefinition.objects.filter(pk=self.test.pk).update(name=long_test)
        TestSection.objects.filter(pk=self.config.section_id).update(name=long_section[:160])
        SectionModelConfig.objects.filter(pk=self.config.pk).update(name=long_config[:160])
        job = self.image_job()
        self.execute()

        # Replace saved image with a tall 1:1 PNG to ensure vertical sizing respects wrapped header height.
        analysis = AnalysisRun.objects.get(test_run=self.runs[0])
        tall_png = BytesIO()
        PILImage.new("RGB", (1200, 1200), "white").save(tall_png, format="PNG")
        analysis.image.storage.delete(analysis.image.name)
        analysis.image.storage.save(analysis.image.name, ContentFile(tall_png.getvalue()))

        url = reverse("analysis-job-pdf", args=[job.pk])
        response = self.client.get(url, {"device_run": self.runs[0].device_run_id})
        self.assertEqual(response.status_code, 200)
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        self.assertEqual(len(reader.pages), 2)
        self.assertEqual(len(reader.pages[1].images), 1)
        self.assertIn(long_section[:40], reader.pages[1].extract_text())

        # Extreme heading length (>1 page of heading space) still renders cleanly without LayoutError.
        TestDefinition.objects.filter(pk=self.test.pk).update(name="Extreme_heading_segment " * 150)
        job_extreme = self.image_job()
        self.execute()
        response = self.client.get(reverse("analysis-job-pdf", args=[job_extreme.pk]),
                                   {"device_run": self.runs[0].device_run_id})
        self.assertEqual(response.status_code, 200)
        reader = PdfReader(BytesIO(b"".join(response.streaming_content)))
        response.close()
        self.assertEqual(sum(len(page.images) for page in reader.pages), 1)
