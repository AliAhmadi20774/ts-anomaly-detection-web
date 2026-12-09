from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from algorithms.models import AnalysisRun


class DualThresholdMigrationTests(TransactionTestCase):
    previous = ("algorithms", "0012_batchanalysisrun_batchanalysistask_and_more")
    target = ("algorithms", "0013_dual_thresholds")

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_existing_configuration_preserves_decisions_and_history_has_no_invented_upper_threshold(self):
        executor = MigrationExecutor(connection)
        executor.migrate([self.previous, ("devices", "0010_allow_repeated_dat_imports")])
        apps = executor.loader.project_state([self.previous]).apps
        user = get_user_model().objects.create_user(username="migration-user")
        device = apps.get_model("devices", "DeviceType").objects.create(name="Device")
        test = apps.get_model("devices", "TestDefinition").objects.create(name="Test", device_type=device, sample_rate_hz=1000)
        batch = apps.get_model("devices", "MeasurementBatch").objects.create(recorded_by_id=user.pk)
        serial = apps.get_model("devices", "DeviceRun").objects.create(batch=batch, device_type=device, serial_number="SN-001")
        run = apps.get_model("devices", "TestRun").objects.create(
            test=test, device_run=serial, device_type=device, device_serial_number="SN-001",
            sample_rate_hz=1000, recorded_by_id=user.pk,
        )
        algorithm, _ = apps.get_model("algorithms", "Algorithm").objects.get_or_create(key="lstm_ae", defaults={"name": "LSTM AE"})
        version = apps.get_model("algorithms", "ModelVersion").objects.create(
            algorithm=algorithm, version=1, architecture_params={}, input_spec={},
        )
        section = apps.get_model("algorithms", "TestSection").objects.create(
            test=test, name="Start", position=0, start_sample=0, end_sample=100,
        )
        config = apps.get_model("algorithms", "SectionModelConfig").objects.create(
            section=section, name="Current", model_version=version, threshold=0.35,
            stride=25, batch_size=100, inference_params={},
        )
        timestamp = timezone.now()
        analysis = apps.get_model("algorithms", "AnalysisRun").objects.create(
            test_run=run, config=config, model_version=version, threshold=0.35,
            source_sample_rate_hz=1000, settings_snapshot={}, status="succeeded",
            started_at=timestamp, finished_at=timestamp,
        )
        apps.get_model("algorithms", "WindowResult").objects.create(
            analysis_run=analysis, start_sample=0, end_sample=50, score=0.5, status="anomaly",
        )
        executor = MigrationExecutor(connection)
        executor.migrate([self.target])
        apps = executor.loader.project_state([self.target]).apps
        saved_config = apps.get_model("algorithms", "SectionModelConfig").objects.get(pk=config.pk)
        self.assertEqual((saved_config.threshold, saved_config.critical_threshold), (0.35, 0.35))
        # Runtime models must only be queried after restoring the current schema.
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        saved = AnalysisRun.objects.get(pk=analysis.pk)
        self.assertIsNone(saved.critical_threshold)
        window = saved.windows.get()
        self.assertEqual((window.score, window.status, window.severity), (0.5, "anomaly", "anomaly"))
