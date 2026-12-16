from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class BatchDeviceTargetsMigrationTests(TransactionTestCase):
    previous = ("algorithms", "0022_model_version_catalog_metadata")
    target = ("algorithms", "0023_analysis_job_device_targets")

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate([target])
        return executor.loader.project_state([target]).apps

    def restore_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_job_keeps_its_devices_and_tasks_after_migration(self):
        self.addCleanup(self.restore_schema)
        old = self.migrate(self.previous)
        user = get_user_model().objects.create_user(username="device-targets-migration")
        batch = old.get_model("devices", "MeasurementBatch").objects.create(recorded_by_id=user.pk)
        device_type = old.get_model("devices", "DeviceType").objects.create(name="Motor")
        devices = old.get_model("devices", "DeviceRun").objects
        first = devices.create(batch=batch, device_type=device_type, serial_number="SN-001")
        second = devices.create(batch=batch, device_type=device_type, serial_number="SN-002")
        test = old.get_model("devices", "TestDefinition").objects.create(name="Current", device_type=device_type, sample_rate_hz=1000)
        job = old.get_model("algorithms", "BatchAnalysisRun").objects.create(batch=batch, requested_by_id=user.pk, status="completed")
        task = old.get_model("algorithms", "BatchAnalysisTask").objects.create(
            job=job, device_run=first, test=test, position=0, status="missing_test",
        )

        current = self.migrate(self.target)
        migrated = current.get_model("algorithms", "BatchAnalysisRun").objects.get(pk=job.pk)
        self.assertCountEqual(migrated.device_runs.values_list("pk", flat=True), [first.pk, second.pk])
        self.assertEqual(migrated.items.get().pk, task.pk)

        restored = self.migrate(self.previous)
        self.assertEqual(restored.get_model("algorithms", "BatchAnalysisRun").objects.get(pk=job.pk).batch_id, batch.pk)
        self.restore_schema()
