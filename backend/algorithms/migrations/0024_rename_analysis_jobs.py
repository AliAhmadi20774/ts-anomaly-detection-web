from django.db import migrations, models
from django.utils.text import camel_case_to_spaces


MODEL_NAMES = (
    ("BatchAnalysisRun", "AnalysisJob"),
    ("BatchAnalysisDeviceSelection", "AnalysisJobDeviceSelection"),
    ("BatchAnalysisTestSelection", "AnalysisJobTestSelection"),
    ("BatchAnalysisTask", "AnalysisJobTask"),
)
CONSTRAINT_NAMES = (
    ("analysisjob", "analysis_jobs", "batch_analysis_status_valid", "analysis_job_status_valid",
     models.CheckConstraint(condition=models.Q(status__in=["queued", "running", "completed", "failed", "interrupted"]),
                            name="analysis_job_status_valid")),
    ("analysisjobdeviceselection", "analysis_job_device_selections", "batch_analysis_device_unique", "analysis_job_device_unique",
     models.UniqueConstraint(fields=["job", "device_run"], name="analysis_job_device_unique")),
    ("analysisjobtestselection", "analysis_job_test_selections", "batch_analysis_test_unique", "analysis_job_test_unique",
     models.UniqueConstraint(fields=["job", "test"], name="analysis_job_test_unique")),
    ("analysisjobtask", "analysis_job_tasks", "batch_analysis_task_position", "analysis_job_task_position",
     models.UniqueConstraint(fields=["job", "position"], name="analysis_job_task_position")),
    ("analysisjobtask", "analysis_job_tasks", "batch_analysis_task_status", "analysis_job_task_status",
     models.CheckConstraint(
         condition=models.Q(status__in=["pending", "running", "succeeded", "failed", "missing_test", "unconfigured", "interrupted"]),
         name="analysis_job_task_status",
     )),
)


def rename_permissions(apps, schema_editor, reverse=False):
    permissions = apps.get_model("auth", "Permission").objects.using(schema_editor.connection.alias)
    for old_name, new_name in MODEL_NAMES:
        old_key, new_key = old_name.lower(), new_name.lower()
        if reverse:
            old_key, new_key = new_key, old_key
        model = apps.get_model("algorithms", new_name)
        label = camel_case_to_spaces(old_name) if reverse else model._meta.verbose_name
        candidates = permissions.filter(content_type__app_label="algorithms", content_type__model__in=[old_key, new_key])
        for action in model._meta.default_permissions:
            candidates.filter(codename=f"{action}_{old_key}").update(
                codename=f"{action}_{new_key}", name=f"Can {action} {label}",
            )


def restore_permissions(apps, schema_editor):
    rename_permissions(apps, schema_editor, reverse=True)


class Migration(migrations.Migration):
    dependencies = [
        ("algorithms", "0023_analysis_job_device_targets"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        *(migrations.RenameModel(old_name, new_name) for old_name, new_name in MODEL_NAMES),
        migrations.AlterModelTable("analysisjob", "analysis_jobs"),
        migrations.AlterModelTable("analysisjobdeviceselection", "analysis_job_device_selections"),
        migrations.AlterModelTable("analysisjobtestselection", "analysis_job_test_selections"),
        migrations.AlterModelTable("analysisjobtask", "analysis_job_tasks"),
        migrations.RenameField("analysisrun", "batch_task", "job_task"),
        migrations.RenameIndex("analysisjob", new_name="analysis_job_queue_idx", old_name="batch_analysis_queue_idx"),
        *(
            migrations.RunSQL(
                f"ALTER TABLE {table} RENAME CONSTRAINT {old_name} TO {new_name}",
                reverse_sql=f"ALTER TABLE {table} RENAME CONSTRAINT {new_name} TO {old_name}",
                state_operations=[
                    migrations.RemoveConstraint(model_name, old_name),
                    migrations.AddConstraint(model_name, constraint),
                ],
            )
            for model_name, table, old_name, new_name, constraint in CONSTRAINT_NAMES
        ),
        migrations.RunPython(rename_permissions, restore_permissions),
    ]
