from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class RemoveTestRunRecordedByMigrationTests(TransactionTestCase):
    previous = ("devices", "0013_remove_test_run_source_indices")
    target = ("devices", "0014_remove_test_run_recorded_by")

    def restore_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_removes_field_and_restores_recorder_from_batch_on_reverse(self):
        self.addCleanup(self.restore_schema)
        executor = MigrationExecutor(connection)
        executor.migrate([self.previous])
        old_apps = executor.loader.project_state([self.previous]).apps

        user = get_user_model().objects.create_user(username="device-migration-user")
        device = old_apps.get_model("devices", "DeviceType").objects.create(name="Motor")
        test = old_apps.get_model("devices", "TestDefinition").objects.create(
            name="Test", device_type=device, sample_rate_hz=1000,
        )
        batch = old_apps.get_model("devices", "MeasurementBatch").objects.create(recorded_by_id=user.pk)
        serial = old_apps.get_model("devices", "DeviceRun").objects.create(
            batch=batch, device_type=device, serial_number="SN-MIG-001",
        )
        run = old_apps.get_model("devices", "TestRun").objects.create(
            test=test, device_run=serial, sample_rate_hz=1000, recorded_by_id=user.pk,
            source_operator_name="dat-operator",
        )

        executor = MigrationExecutor(connection)
        executor.migrate([self.target])
        current_apps = executor.loader.project_state([self.target]).apps
        test_run_model = current_apps.get_model("devices", "TestRun")
        self.assertNotIn("recorded_by", [field.name for field in test_run_model._meta.get_fields()])
        migrated_run = test_run_model.objects.get(pk=run.pk)
        self.assertEqual(migrated_run.source_operator_name, "dat-operator")
        self.assertEqual(migrated_run.device_run.batch.recorded_by_id, user.pk)

        executor = MigrationExecutor(connection)
        executor.migrate([self.previous])
        reverted_apps = executor.loader.project_state([self.previous]).apps
        reverted_run = reverted_apps.get_model("devices", "TestRun").objects.get(pk=run.pk)
        self.assertEqual(reverted_run.recorded_by_id, user.pk)
        self.restore_schema()
