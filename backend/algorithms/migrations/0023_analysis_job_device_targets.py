import django.db.models.deletion
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def save_device_selections(apps, schema_editor):
    alias = schema_editor.connection.alias
    jobs = apps.get_model("algorithms", "BatchAnalysisRun").objects.using(alias)
    device_runs = apps.get_model("devices", "DeviceRun").objects.using(alias)
    if jobs.exclude(batch_id__in=device_runs.order_by().values("batch_id")).exists():
        raise RuntimeError("Cannot migrate an analysis request whose batch has no device runs.")
    schema_editor.execute(
        """
        INSERT INTO batch_analysis_device_selections (job_id, device_run_id)
        SELECT analysis.id, device.id
        FROM batch_analysis_runs AS analysis
        JOIN device_runs AS device ON device.batch_id = analysis.batch_id
        """
    )
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def restore_batch_ids(apps, schema_editor):
    alias = schema_editor.connection.alias
    jobs = apps.get_model("algorithms", "BatchAnalysisRun").objects.using(alias)
    selections = apps.get_model("algorithms", "BatchAnalysisDeviceSelection").objects.using(alias)
    for job_id in jobs.order_by().values_list("pk", flat=True).iterator():
        batches = list(selections.filter(job_id=job_id).order_by("device_run__batch_id").values_list(
            "device_run__batch_id", flat=True,
        ).distinct()[:2])
        if len(batches) != 1:
            raise IrreversibleError("A request without exactly one source batch cannot use the old schema.")
        jobs.filter(pk=job_id).update(batch_id=batches[0])
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    dependencies = [("algorithms", "0022_model_version_catalog_metadata")]

    operations = [
        migrations.CreateModel(
            name="BatchAnalysisDeviceSelection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("device_run", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="devices.devicerun")),
                ("job", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name="device_selections", to="algorithms.batchanalysisrun",
                )),
            ],
            options={
                "db_table": "batch_analysis_device_selections",
                "constraints": [models.UniqueConstraint(fields=("job", "device_run"), name="batch_analysis_device_unique")],
            },
        ),
        migrations.AddField(
            model_name="batchanalysisrun",
            name="device_runs",
            field=models.ManyToManyField(
                related_name="analysis_jobs", through="algorithms.BatchAnalysisDeviceSelection", to="devices.devicerun",
            ),
        ),
        migrations.RemoveConstraint(model_name="batchanalysisrun", name="batch_analysis_one_active"),
        migrations.RemoveIndex(model_name="batchanalysisrun", name="batch_analysis_created_idx"),
        migrations.AlterField(
            model_name="batchanalysisrun",
            name="batch",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.PROTECT, related_name="analysis_jobs", to="devices.measurementbatch",
            ),
        ),
        migrations.RunPython(save_device_selections, restore_batch_ids),
        migrations.RemoveField(model_name="batchanalysisrun", name="batch"),
    ]
