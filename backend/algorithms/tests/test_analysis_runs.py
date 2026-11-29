from copy import deepcopy
from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import TransactionTestCase, override_settings
import torch

from algorithms.services.artifacts import register_weights
from algorithms.services.inference import AnalysisExecutionError, run_analysis
from algorithms.models import (
    Algorithm, AnalysisRun, ModelVersion, SectionModelConfig, SectionModelInput, TestSection, WindowResult,
)
from algorithms.runtimes.lstm_ae import LSTMArchitecture, LSTMAutoencoder
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun


class AnalysisRunTests(TransactionTestCase):
    """Use real commits to exercise execution outside database transactions."""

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
        user = get_user_model().objects.create_user(username="analysis-history-test")
        device = DeviceType.objects.create(name="Device")
        self.definition = TestDefinition.objects.create(name="Test", device_type=device, sample_rate_hz=1000)
        batch = MeasurementBatch.objects.create(recorded_by=user)
        serial = DeviceRun.objects.create(batch=batch, device_type=device, serial_number="HISTORY-001")
        self.test_run = TestRun.objects.create(test=self.definition, device_run=serial, recorded_by=user)
        self.signal = SignalDefinition.objects.create(test=self.definition, name="current_a")
        SignalTrace.objects.create(test_run=self.test_run, signal_definition=self.signal, samples=[1, 2, 3, 4])
        algorithm, _ = Algorithm.objects.get_or_create(key="lstm_ae", defaults={"name": "LSTM Autoencoder"})
        self.version = ModelVersion.objects.create(
            algorithm=algorithm, version=1, architecture_params={"hidden_size": 2, "num_layers": 1, "dropout": 0},
            input_spec={"features": ["current_a"], "sample_rate_hz": 1000},
            preprocessing={"schema_version": 1, "steps": [{"type": "window", "size": 2, "tail": "drop"}]},
        )
        self.section = TestSection.objects.create(
            test=self.definition, name="Section", position=0, start_sample=0, end_sample=4,
        )
        self.config = SectionModelConfig.objects.create(
            section=self.section, name="Current", model_version=self.version,
            threshold=2.5, critical_threshold=2.5, stride=1, batch_size=2, inference_params={"reconstruction_repeats": 2},
        )
        SectionModelInput.objects.create(config=self.config, feature_name="current_a", signal=self.signal)
        self.runtime = SimpleNamespace(algorithm_key="lstm_ae", features=("current_a",), predict=self.predict)

    def predict(self, data, *, reconstruction_repeats):
        self.assertFalse(connection.in_atomic_block)
        self.assertTrue(transaction.get_autocommit())
        active = AnalysisRun.objects.get(status=AnalysisRun.Status.RUNNING)
        self.assertIsNone(active.finished_at)
        self.assertEqual(active.windows.count(), 0)
        return SimpleNamespace(
            scores=torch.tensor(data, dtype=torch.float64).square().mean(dim=(1, 2)),
            reconstruction_repeats=reconstruction_repeats,
        )

    def execute(self):
        with patch("algorithms.services.inference.load_model", return_value=self.runtime):
            return run_analysis(self.test_run.pk, self.config.pk)

    def test_success_persists_one_joint_score_per_window_and_settings(self):
        analysis = self.execute()
        analysis.refresh_from_db()
        self.assertEqual(analysis.status, AnalysisRun.Status.SUCCEEDED)
        self.assertGreaterEqual(analysis.finished_at, analysis.started_at)
        self.assertEqual(analysis.error_message, "")
        self.assertEqual((analysis.test_run_id, analysis.config_id, analysis.model_version_id), (
            self.test_run.pk, self.config.pk, self.version.pk,
        ))
        self.assertEqual(analysis.threshold, 2.5)
        self.assertEqual(analysis.source_sample_rate_hz, 1000)
        self.assertEqual(list(analysis.windows.values_list("start_sample", "end_sample", "score", "status")), [
            (0, 2, 2.5, "normal"), (1, 3, 6.5, "anomaly"), (2, 4, 12.5, "anomaly"),
        ])
        snapshot = analysis.settings_snapshot
        self.assertEqual(snapshot["schema_version"], 1)
        self.assertEqual(snapshot["section"]["id"], str(self.section.pk))
        self.assertEqual((snapshot["section"]["start_sample"], snapshot["section"]["end_sample"]), (0, 4))
        self.assertEqual(snapshot["model"]["architecture_params"], self.version.architecture_params)
        self.assertEqual(snapshot["model"]["preprocessing"], self.version.preprocessing)
        self.assertEqual(snapshot["inputs"], [{
            "feature_name": "current_a", "signal_id": str(self.signal.pk), "signal_name": "current_a",
        }])
        self.assertEqual((snapshot["stride"], snapshot["batch_size"], snapshot["inference_params"]), (
            1, 2, {"reconstruction_repeats": 2},
        ))

    def test_later_edits_do_not_change_saved_settings_scores_or_times(self):
        analysis = self.execute()
        snapshot = deepcopy(analysis.settings_snapshot)
        SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100, inference_params={"reconstruction_repeats": 1})
        TestSection.objects.filter(pk=self.section.pk).update(name="Renamed", end_sample=100)
        ModelVersion.objects.filter(pk=self.version.pk).update(architecture_params={"hidden_size": 300})
        SignalDefinition.objects.filter(pk=self.signal.pk).update(name="Renamed signal")
        TestRun.objects.filter(pk=self.test_run.pk).update(sample_rate_hz=500)
        analysis.refresh_from_db()
        self.assertEqual(analysis.settings_snapshot, snapshot)
        self.assertEqual((analysis.threshold, analysis.source_sample_rate_hz), (2.5, 1000))
        self.assertEqual([(w.start_time_s, w.end_time_s) for w in analysis.windows.all()], [
            (0, 0.002), (0.001, 0.003), (0.002, 0.004),
        ])
        self.assertEqual(list(analysis.windows.values_list("status", flat=True)), ["normal", "anomaly", "anomaly"])

    def test_edits_during_execution_do_not_replace_the_active_snapshot(self):
        def load_and_edit(version):
            self.assertFalse(connection.in_atomic_block)
            SectionModelConfig.objects.filter(pk=self.config.pk).update(threshold=100, critical_threshold=100, stride=2)
            ModelVersion.objects.filter(pk=self.version.pk).update(preprocessing=None)
            return self.runtime

        with patch("algorithms.services.inference.load_model", side_effect=load_and_edit):
            analysis = run_analysis(self.test_run.pk, self.config.pk)
        self.assertEqual(analysis.threshold, 2.5)
        self.assertEqual(analysis.settings_snapshot["stride"], 1)
        self.assertIsNotNone(analysis.settings_snapshot["model"]["preprocessing"])
        self.assertEqual(analysis.windows.count(), 3)

    def test_repeated_calls_create_independent_history(self):
        first = self.execute()
        second = self.execute()
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(AnalysisRun.objects.count(), 2)
        self.assertEqual((first.windows.count(), second.windows.count()), (3, 3))

    def test_late_inference_failure_leaves_no_partial_results(self):
        calls = 0

        def fail_second_batch(data, *, reconstruction_repeats):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Test inference failure")
            return self.predict(data, reconstruction_repeats=reconstruction_repeats)

        self.runtime.predict = fail_second_batch
        with self.assertRaises(AnalysisExecutionError) as caught:
            self.execute()
        analysis = AnalysisRun.objects.get()
        self.assertEqual(caught.exception.analysis_run_id, analysis.pk)
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)
        self.assertEqual(str(caught.exception.__cause__), "Test inference failure")
        self.assertEqual(analysis.status, AnalysisRun.Status.FAILED)
        self.assertEqual(analysis.error_message, "Test inference failure")
        self.assertIsNotNone(analysis.finished_at)
        self.assertEqual(analysis.windows.count(), 0)

    def test_partial_database_inserts_roll_back_before_marking_failed(self):
        create = WindowResult.objects.bulk_create

        def insert_then_fail(windows, **options):
            create(windows[:1], **options)
            raise IntegrityError("Test persistence failure")

        with patch("algorithms.services.inference.WindowResult.objects.bulk_create", side_effect=insert_then_fail):
            with self.assertRaises(AnalysisExecutionError) as caught:
                self.execute()
        self.assertIsInstance(caught.exception.__cause__, IntegrityError)
        analysis = AnalysisRun.objects.get()
        self.assertEqual(analysis.status, AnalysisRun.Status.FAILED)
        self.assertEqual(WindowResult.objects.count(), 0)

    def test_failure_to_commit_success_also_rolls_back_all_windows(self):
        save = AnalysisRun.save

        def fail_success(instance, *args, **options):
            if instance.status == AnalysisRun.Status.SUCCEEDED:
                raise DatabaseError("Test completion failure")
            return save(instance, *args, **options)

        with patch.object(AnalysisRun, "save", autospec=True, side_effect=fail_success):
            with self.assertRaises(AnalysisExecutionError) as caught:
                self.execute()
        self.assertIsInstance(caught.exception.__cause__, DatabaseError)
        self.assertEqual(AnalysisRun.objects.get().status, AnalysisRun.Status.FAILED)
        self.assertEqual(WindowResult.objects.count(), 0)

    def test_database_outage_during_failure_recording_preserves_original_error(self):
        save = AnalysisRun.save

        def fail_recording(instance, *args, **options):
            if instance.status == AnalysisRun.Status.FAILED:
                raise DatabaseError("Test database outage")
            return save(instance, *args, **options)

        def fail_inference(*args, **options):
            raise RuntimeError("Original model failure")

        self.runtime.predict = fail_inference
        with patch.object(AnalysisRun, "save", autospec=True, side_effect=fail_recording):
            with self.assertLogs("algorithms.services.inference", level="ERROR"):
                with self.assertRaises(AnalysisExecutionError) as caught:
                    self.execute()
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)
        self.assertEqual(str(caught.exception.__cause__), "Original model failure")
        self.assertEqual(AnalysisRun.objects.get().status, AnalysisRun.Status.RUNNING)
        self.assertEqual(WindowResult.objects.count(), 0)

    def test_missing_measured_data_is_recorded_as_failure_without_loading(self):
        SignalTrace.objects.all().delete()
        with patch("algorithms.services.inference.load_model") as load:
            with self.assertRaises(AnalysisExecutionError) as caught:
                run_analysis(self.test_run.pk, self.config.pk)
            load.assert_not_called()
        self.assertIsInstance(caught.exception.__cause__, ValidationError)
        self.assertIn("Missing measured signal", str(caught.exception.__cause__))
        self.assertEqual(AnalysisRun.objects.get().status, AnalysisRun.Status.FAILED)

    def test_invalid_configuration_and_missing_ids_create_no_attempt(self):
        with self.assertRaises(TestRun.DoesNotExist):
            run_analysis(uuid4(), self.config.pk)
        self.config.inputs.all().delete()
        with self.assertRaisesMessage(ValidationError, "explicit signal binding"):
            run_analysis(self.test_run.pk, self.config.pk)
        self.assertEqual(AnalysisRun.objects.count(), 0)

    def test_caller_transaction_is_rejected_before_any_database_work(self):
        with transaction.atomic(), self.assertNumQueries(0):
            with self.assertRaisesMessage(RuntimeError, "outside a database transaction"):
                run_analysis(self.test_run.pk, self.config.pk)
        self.assertEqual(AnalysisRun.objects.count(), 0)

    def test_real_weights_to_persisted_results(self):
        model = LSTMAutoencoder(LSTMArchitecture(2, 1, 0), ("current_a",))
        stream = BytesIO()
        torch.save(model.state_dict(), stream)
        artifact = register_weights(self.version.pk, ContentFile(stream.getvalue()), device_folder="device")
        analysis = run_analysis(self.test_run.pk, self.config.pk)
        self.assertEqual(analysis.status, AnalysisRun.Status.SUCCEEDED)
        self.assertEqual(analysis.windows.count(), 3)
        self.assertEqual(analysis.settings_snapshot["model"]["weights"]["id"], str(artifact.pk))
        self.assertEqual(analysis.settings_snapshot["model"]["weights"]["file"], artifact.file.name)

    def test_history_protects_sources_and_owns_its_windows(self):
        analysis = self.execute()
        for source in (self.test_run, self.config, self.version):
            with self.subTest(source=type(source).__name__), self.assertRaises(ProtectedError):
                source.delete()
        analysis.delete()
        self.assertEqual(WindowResult.objects.count(), 0)

    def test_invalid_window_values_and_duplicates_are_rejected_by_database(self):
        analysis = self.execute()
        for overrides in (
            {"start_sample": -1}, {"end_sample": 10}, {"score": -1}, {"score": float("inf")},
            {"score": float("nan")}, {"status": "unknown"},
        ):
            window = WindowResult(**{
                "analysis_run": analysis, "start_sample": 10, "end_sample": 12,
                "score": 1, "status": "normal", **overrides,
            })
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValidationError):
                    window.full_clean()
                with self.assertRaises(IntegrityError), transaction.atomic():
                    window.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            WindowResult.objects.create(analysis_run=analysis, start_sample=0, end_sample=2, score=1, status="normal")

    def test_run_status_times_and_numeric_values_are_constrained(self):
        analysis = self.execute()
        for changes in (
            {"status": "unknown"}, {"status": "running"}, {"status": "failed"},
            {"finished_at": None}, {"finished_at": analysis.started_at - timedelta(seconds=1)},
            {"threshold": -1}, {"threshold": float("nan")}, {"threshold": float("inf")},
            {"critical_threshold": 1}, {"critical_threshold": float("inf")}, {"critical_threshold": float("nan")},
            {"source_sample_rate_hz": 0}, {"source_sample_rate_hz": float("inf")}, {"settings_snapshot": []},
        ):
            with self.subTest(changes=changes), self.assertRaises(IntegrityError), transaction.atomic():
                AnalysisRun.objects.filter(pk=analysis.pk).update(**changes)
        analysis.status = AnalysisRun.Status.FAILED
        analysis.error_message = "Failed"
        analysis.full_clean()

    def test_dual_thresholds_are_saved_and_severity_respects_both_boundaries(self):
        self.config.critical_threshold = 6.5
        self.config.save(update_fields=["critical_threshold"])
        analysis = self.execute()
        self.assertEqual((analysis.threshold, analysis.critical_threshold), (2.5, 6.5))
        self.assertEqual([window.severity for window in analysis.windows.all()], ["normal", "warning", "critical"])
        SectionModelConfig.objects.filter(pk=self.config.pk).update(critical_threshold=100)
        analysis.refresh_from_db()
        self.assertEqual(analysis.critical_threshold, 6.5)
        self.assertEqual([window.severity for window in analysis.windows.all()], ["normal", "warning", "critical"])
