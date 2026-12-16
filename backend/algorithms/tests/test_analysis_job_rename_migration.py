from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class AnalysisJobRenameMigrationTests(TransactionTestCase):
    previous = "0023_analysis_job_device_targets"
    target = "0024_rename_analysis_jobs"

    def migrate(self, target):
        call_command("migrate", "algorithms", target, interactive=False, verbosity=0)
        return MigrationExecutor(connection).loader.project_state([("algorithms", target)]).apps

    def test_rename_preserves_job_records_and_granted_permissions(self):
        self.addCleanup(call_command, "migrate", interactive=False, verbosity=0)
        old = self.migrate(self.previous)
        user = get_user_model().objects.create_user(username="analysis-job-migration")
        group = Group.objects.create(name="Analysis operators")
        user.groups.add(group)
        permission = Permission.objects.get(content_type__app_label="algorithms", codename="view_batchanalysisrun")
        group.permissions.add(permission)
        batch = old.get_model("devices", "MeasurementBatch").objects.create(recorded_by_id=user.pk)
        device_type = old.get_model("devices", "DeviceType").objects.create(name="Motor")
        device = old.get_model("devices", "DeviceRun").objects.create(
            batch=batch, device_type=device_type, serial_number="SN-001",
        )
        test = old.get_model("devices", "TestDefinition").objects.create(
            name="Current", device_type=device_type, sample_rate_hz=1000,
        )
        job = old.get_model("algorithms", "BatchAnalysisRun").objects.create(requested_by_id=user.pk, status="completed")
        old.get_model("algorithms", "BatchAnalysisDeviceSelection").objects.create(job=job, device_run=device)
        old.get_model("algorithms", "BatchAnalysisTestSelection").objects.create(job=job, test=test, test_name=test.name)
        task = old.get_model("algorithms", "BatchAnalysisTask").objects.create(
            job=job, device_run=device, test=test, position=0, status="missing_test",
        )

        current = self.migrate(self.target)
        renamed = current.get_model("algorithms", "AnalysisJob").objects.get(pk=job.pk)
        self.assertEqual(renamed.device_runs.get().pk, device.pk)
        self.assertEqual(renamed.tests.get().pk, test.pk)
        self.assertEqual(renamed.items.get().pk, task.pk)
        self.assertTrue(get_user_model().objects.get(pk=user.pk).has_perm("algorithms.view_analysisjob"))
        self.assertEqual(group.permissions.get().pk, permission.pk)

        restored = self.migrate(self.previous)
        self.assertTrue(restored.get_model("algorithms", "BatchAnalysisRun").objects.filter(pk=job.pk).exists())
        self.assertTrue(get_user_model().objects.get(pk=user.pk).has_perm("algorithms.view_batchanalysisrun"))
