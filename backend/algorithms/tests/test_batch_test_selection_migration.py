from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class BatchTestSelectionMigrationTests(TransactionTestCase):
    previous = ("algorithms", "0016_model_weights_validation")
    target = ("algorithms", "0017_batch_analysis_test_selections")

    def restore_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_old_jobs_keep_their_selection_and_saved_test_names(self):
        self.addCleanup(self.restore_schema)
        executor = MigrationExecutor(connection)
        executor.migrate([self.previous])
        old = executor.loader.project_state([self.previous]).apps
        user = get_user_model().objects.create_user(username="test-selection-migration")
        device_type = old.get_model("devices", "DeviceType").objects.create(name="Motor")
        tests = old.get_model("devices", "TestDefinition").objects
        first = tests.create(name="Current name", device_type=device_type, sample_rate_hz=1000)
        second = tests.create(name="Other current name", device_type=device_type, sample_rate_hz=1000)
        batch = old.get_model("devices", "MeasurementBatch").objects.create(recorded_by_id=user.pk)
        serial = old.get_model("devices", "DeviceRun").objects.create(batch=batch, device_type=device_type, serial_number="SN-001")
        jobs = old.get_model("algorithms", "BatchAnalysisRun").objects
        all_tests = jobs.create(batch=batch, requested_by_id=user.pk, max_workers=1, status="completed")
        single = jobs.create(batch=batch, requested_by_id=user.pk, max_workers=1, test=first, test_name="Old single name")
        tasks = old.get_model("algorithms", "BatchAnalysisTask").objects
        for position, (definition, name) in enumerate([(first, "Old first name"), (second, "Old second name"), (first, "Old first name")]):
            tasks.create(job=all_tests, position=position, device_run=serial, serial_number="SN-001",
                         test=definition, test_name=name, status="missing_test")

        executor = MigrationExecutor(connection)
        executor.migrate([self.target])
        current = executor.loader.project_state([self.target]).apps
        jobs = current.get_model("algorithms", "BatchAnalysisRun").objects
        saved_all, saved_single = jobs.get(pk=all_tests.pk), jobs.get(pk=single.pk)
        self.assertTrue(saved_all.all_tests)
        self.assertFalse(saved_single.all_tests)
        self.assertCountEqual(saved_all.test_selections.values_list("test_id", "test_name"), [
            (first.pk, "Old first name"), (second.pk, "Old second name"),
        ])
        self.assertEqual(list(saved_single.test_selections.values_list("test_id", "test_name")), [(first.pk, "Old single name")])
        self.assertEqual(saved_all.items.count(), 3)

        executor = MigrationExecutor(connection)
        executor.migrate([self.previous])
        jobs = executor.loader.project_state([self.previous]).apps.get_model("algorithms", "BatchAnalysisRun").objects
        self.assertIsNone(jobs.get(pk=all_tests.pk).test_id)
        self.assertEqual(jobs.values_list("test_id", "test_name").get(pk=single.pk), (first.pk, "Old single name"))
        self.restore_schema()
