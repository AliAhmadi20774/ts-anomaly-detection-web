from io import BytesIO
from tempfile import TemporaryDirectory
from threading import Barrier, Lock, get_ident
from time import sleep
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
import torch

from algorithms.services.artifacts import register_weights
from algorithms.batch.execution import run_batch_analysis
from algorithms.services.inference import _read_configuration
from algorithms.services.loading import load_model
from algorithms.services.model_cache import ModelCache, model_cache
from algorithms.models import Algorithm, AnalysisRun, ModelVersion, SectionModelConfig, SectionModelInput, TestSection
from algorithms.runtimes.lstm_ae import LSTMArchitecture, LSTMAutoencoder
from algorithms.services.signal_data import SignalData
from devices.models import DeviceRun, DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun


class BatchAnalysisTests(TransactionTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        threads = torch.get_num_threads()
        torch.set_num_threads(1)
        cls.addClassCleanup(torch.set_num_threads, threads)

    def setUp(self):
        model_cache.clear()
        self.addCleanup(model_cache.clear)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = override_settings(MEDIA_ROOT=directory.name)
        settings.enable()
        self.addCleanup(settings.disable)
        user = get_user_model().objects.create_user(username="batch-test")
        self.device = DeviceType.objects.create(name="Device")
        self.definition = TestDefinition.objects.create(name="Current test", device_type=self.device, sample_rate_hz=1000)
        self.other_test = TestDefinition.objects.create(name="Other test", device_type=self.device, sample_rate_hz=1000)
        self.batch = MeasurementBatch.objects.create(recorded_by=user)
        signal = SignalDefinition.objects.create(test=self.definition, name="current_a")
        self.runs = []
        for index in range(2):
            serial = DeviceRun.objects.create(batch=self.batch, device_type=self.device, serial_number=f"SN-00{index + 1}")
            run = TestRun.objects.create(test=self.definition, device_run=serial, recorded_by=user)
            SignalTrace.objects.create(test_run=run, signal_definition=signal, samples=[1, 2, 3, 4])
            self.runs.append(run)
        TestRun.objects.create(test=self.other_test, device_run=self.runs[0].device_run, recorded_by=user)
        algorithm, _ = Algorithm.objects.get_or_create(key="lstm_ae", defaults={"name": "LSTM Autoencoder"})
        self.version = ModelVersion.objects.create(
            algorithm=algorithm, version=1, architecture_params={"hidden_size": 2, "num_layers": 1, "dropout": 0},
            input_spec={"features": ["current_a"], "sample_rate_hz": 1000},
            preprocessing={"schema_version": 1, "steps": [{"type": "window", "size": 2, "tail": "drop"}]},
        )
        self.configs = []
        for index, threshold in enumerate((2.5, 10)):
            section = TestSection.objects.create(
                test=self.definition, name=f"Section {index + 1}", position=index, start_sample=0, end_sample=4,
            )
            config = SectionModelConfig.objects.create(
                section=section, model_version=self.version, name="Current", threshold=threshold, critical_threshold=threshold,
                stride=1, batch_size=2, inference_params={"reconstruction_repeats": 2},
            )
            SectionModelInput.objects.create(config=config, feature_name="current_a", signal=signal)
            self.configs.append(config)
        self.runtime = SimpleNamespace(algorithm_key="lstm_ae", features=("current_a",), predict=self.predict)

    @staticmethod
    def predict(data, *, reconstruction_repeats):
        return SimpleNamespace(
            scores=torch.tensor(data, dtype=torch.float64).square().mean(dim=(1, 2)),
            reconstruction_repeats=reconstruction_repeats,
        )

    def execute(self, **options):
        return run_batch_analysis(self.batch.pk, max_workers=2, **options)

    def test_selected_test_overlaps_workers_reuses_weights_and_keeps_each_sections_threshold(self):
        readers = set()
        barrier = Barrier(2)
        lock = Lock()
        progress = []
        caller = get_ident()
        model_busy = Lock()
        snapshots = []
        read_queries = []
        load_signals = SignalData.load

        def prepare_together(*args):
            with lock:
                readers.add(get_ident())
            barrier.wait(timeout=15)
            return _read_configuration(*args)

        def read_once(requirements):
            with CaptureQueriesContext(connection) as queries:
                snapshot = load_signals(requirements)
            snapshots.append(snapshot)
            read_queries.extend(queries.captured_queries)
            return snapshot

        def report(done, total):
            self.assertEqual(get_ident(), caller)
            progress.append((done, total))

        def predict_without_reentry(*args, **kwargs):
            self.assertTrue(model_busy.acquire(blocking=False), "Shared runtime was called concurrently.")
            try:
                # Give another prepared worker time to request this same model.
                sleep(0.01)
                return self.predict(*args, **kwargs)
            finally:
                model_busy.release()

        self.runtime.predict = predict_without_reentry

        with patch("algorithms.services.inference._read_configuration", side_effect=prepare_together), patch(
            "algorithms.services.inference._read_signals", side_effect=AssertionError("Batch samples must not be read again."),
        ), patch("algorithms.batch.execution.SignalData.load", side_effect=read_once) as read, patch(
            "algorithms.services.inference.load_model", return_value=self.runtime,
        ) as load:
            result = self.execute(test_id=self.definition.pk, on_progress=report)
        self.assertEqual(len(readers), 2)
        read.assert_called_once()
        self.assertEqual(len(read_queries), 1)
        self.assertEqual(len(snapshots[0].traces), 2)
        load.assert_called_once()
        self.assertEqual((result.succeeded, result.failed, result.skipped), (4, 0, 0))
        self.assertEqual(progress, [(index, 4) for index in range(5)])
        self.assertEqual([item.serial_number for item in result.items], ["SN-001", "SN-001", "SN-002", "SN-002"])
        self.assertEqual(AnalysisRun.objects.count(), 4)
        for item in result.items:
            analysis = AnalysisRun.objects.get(pk=item.analysis_run_id)
            self.assertEqual(list(analysis.windows.values_list("score", flat=True)), [2.5, 6.5, 12.5])
            self.assertEqual(list(analysis.windows.values_list("start_sample", "end_sample")), [(0, 2), (1, 3), (2, 4)])
            self.assertEqual(analysis.windows.filter(status="anomaly").count(), 2 if analysis.threshold == 2.5 else 1)

    def test_all_tests_preserve_missing_and_unconfigured_tests_as_skips(self):
        with patch("algorithms.services.inference.load_model", return_value=self.runtime):
            result = self.execute()
        self.assertEqual((result.succeeded, result.failed, result.skipped), (4, 0, 2))
        self.assertEqual({item.status for item in result.items}, {"succeeded", "missing_test", "unconfigured"})
        for item in result.items:
            if item.status in ("missing_test", "unconfigured"):
                self.assertIsNone(item.analysis_run_id)

    def test_one_serials_data_failure_does_not_stop_other_serials(self):
        SignalTrace.objects.filter(test_run=self.runs[1]).delete()
        with patch("algorithms.services.inference.load_model", return_value=self.runtime) as load:
            result = self.execute(test_id=self.definition.pk)
        load.assert_called_once()
        self.assertEqual((result.succeeded, result.failed), (2, 2))
        for item in result.items:
            analysis = AnalysisRun.objects.get(pk=item.analysis_run_id)
            self.assertEqual(analysis.status, item.status)
            self.assertEqual(analysis.windows.count(), 0 if item.status == "failed" else 3)

    def test_mixed_model_failure_isolates_the_serial_with_bad_input(self):
        SignalTrace.objects.filter(test_run=self.runs[1]).update(samples=[5, 6, 7, 8])

        def reject_second_serial(data, **params):
            if any(window[0][0] >= 5 for window in data):
                raise ValueError("Unsupported model input.")
            return self.predict(data, **params)

        self.runtime.predict = reject_second_serial
        with patch("algorithms.services.inference.load_model", return_value=self.runtime):
            result = self.execute(test_id=self.definition.pk)
        self.assertEqual([item.status for item in result.items], ["succeeded", "succeeded", "failed", "failed"])
        for item in result.items:
            analysis = AnalysisRun.objects.get(pk=item.analysis_run_id)
            self.assertEqual(analysis.status, item.status)
            self.assertEqual(analysis.windows.count(), 3 if item.status == "succeeded" else 0)

    def test_invalid_configuration_is_reported_without_stopping_valid_sections(self):
        self.configs[1].inputs.all().delete()
        with patch("algorithms.services.inference.load_model", return_value=self.runtime):
            result = self.execute(test_id=self.definition.pk)
        self.assertEqual((result.succeeded, result.failed), (2, 2))
        self.assertTrue(all(item.analysis_run_id is None for item in result.items if item.status == "failed"))
        self.assertEqual(AnalysisRun.objects.count(), 2)

    def test_repeated_batches_reuse_loaded_model_but_create_new_history(self):
        with patch("algorithms.services.inference.load_model", return_value=self.runtime) as load:
            first = self.execute(test_id=self.definition.pk)
            SignalTrace.objects.filter(test_run__in=self.runs).update(samples=[5, 6, 7, 8])
            second = self.execute(test_id=self.definition.pk)
        load.assert_called_once()
        self.assertEqual(AnalysisRun.objects.count(), 8)
        self.assertTrue({item.analysis_run_id for item in first.items}.isdisjoint(item.analysis_run_id for item in second.items))
        for item in second.items:
            self.assertEqual(list(AnalysisRun.objects.get(pk=item.analysis_run_id).windows.values_list("score", flat=True)), [30.5, 42.5, 56.5])

    def test_multiple_models_are_each_loaded_once(self):
        version = ModelVersion.objects.create(
            algorithm=self.version.algorithm, version=2, architecture_params=self.version.architecture_params,
            input_spec=self.version.input_spec, preprocessing=self.version.preprocessing,
        )
        self.configs[1].model_version = version
        self.configs[1].save()
        with patch("algorithms.services.inference.load_model", side_effect=lambda version: self.runtime) as load:
            result = self.execute(test_id=self.definition.pk, model_cache=ModelCache())
        self.assertEqual(result.succeeded, 4)
        self.assertEqual(load.call_count, 2)
        self.assertEqual({call.args[0].pk for call in load.call_args_list}, {version.pk, self.version.pk})

    def test_real_weights_run_from_shared_cpu_model_in_worker_threads(self):
        model = LSTMAutoencoder(LSTMArchitecture(2, 1, 0), ("current_a",))
        stream = BytesIO()
        torch.save(model.state_dict(), stream)
        register_weights(self.version.pk, ContentFile(stream.getvalue()), device_folder="device")
        with patch("algorithms.runtimes.lstm_ae.get_torch_device", return_value=torch.device("cpu")), patch(
            "algorithms.services.inference.load_model", wraps=load_model,
        ) as load:
            result = self.execute(test_id=self.definition.pk)
        load.assert_called_once()
        self.assertEqual((result.succeeded, result.failed), (4, 0))
        self.assertEqual(sum(AnalysisRun.objects.get(pk=item.analysis_run_id).windows.count() for item in result.items), 12)

    def test_empty_batch_and_unconfigured_selection_never_load_a_model(self):
        empty = MeasurementBatch.objects.create(recorded_by=self.batch.recorded_by)
        with patch("algorithms.services.inference.load_model") as load:
            result = run_batch_analysis(empty.pk)
            unconfigured = self.execute(test_id=self.other_test.pk)
        load.assert_not_called()
        self.assertEqual(result.items, ())
        self.assertEqual((unconfigured.succeeded, unconfigured.failed, unconfigured.skipped), (0, 0, 2))

    def test_invalid_selection_and_worker_counts_fail_before_creating_history(self):
        for workers in (0, -1, True, 1.5):
            with self.subTest(workers=workers), self.assertRaises(ValueError):
                run_batch_analysis(self.batch.pk, max_workers=workers)
        with self.assertRaises(MeasurementBatch.DoesNotExist):
            run_batch_analysis(uuid4())
        other_device = DeviceType.objects.create(name="Other device")
        other = TestDefinition.objects.create(name="Foreign test", device_type=other_device, sample_rate_hz=1000)
        with self.assertRaises(ValidationError):
            self.execute(test_id=other.pk)
        self.assertEqual(AnalysisRun.objects.count(), 0)

    def test_caller_transaction_is_rejected_and_progress_errors_do_not_stop_results(self):
        with transaction.atomic(), self.assertNumQueries(0):
            with self.assertRaisesMessage(RuntimeError, "outside a database transaction"):
                run_batch_analysis(self.batch.pk)

        def fail_progress(*args):
            raise RuntimeError("Broken UI callback")

        with patch("algorithms.services.inference.load_model", return_value=self.runtime), self.assertLogs("algorithms.batch.execution", level="ERROR"):
            result = self.execute(test_id=self.definition.pk, on_progress=fail_progress)
        self.assertEqual(result.succeeded, 4)
