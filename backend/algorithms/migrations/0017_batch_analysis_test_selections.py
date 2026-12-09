from itertools import chain, islice

from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import Count, OuterRef, Subquery


def save_existing_selections(apps, schema_editor):
    alias = schema_editor.connection.alias
    jobs = apps.get_model("algorithms", "BatchAnalysisRun").objects.using(alias)
    tasks = apps.get_model("algorithms", "BatchAnalysisTask").objects.using(alias)
    selections = apps.get_model("algorithms", "BatchAnalysisTestSelection")

    single = jobs.filter(test_id__isnull=False)
    single.update(all_tests=False)
    single_rows = single.order_by().values_list("id", "test_id", "test_name").iterator()
    all_rows = (
        tasks.filter(job__all_tests=True).order_by("job_id", "test_id", "position")
        .distinct("job_id", "test_id").values_list("job_id", "test_id", "test_name").iterator()
    )
    rows = (selections(job_id=job_id, test_id=test_id, test_name=name) for job_id, test_id, name in chain(single_rows, all_rows))
    while batch := list(islice(rows, 1000)):
        selections.objects.using(alias).bulk_create(batch)
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def restore_single_selections(apps, schema_editor):
    alias = schema_editor.connection.alias
    jobs = apps.get_model("algorithms", "BatchAnalysisRun").objects.using(alias)
    selections = apps.get_model("algorithms", "BatchAnalysisTestSelection").objects.using(alias)
    picked_jobs = jobs.filter(all_tests=False)
    if picked_jobs.annotate(test_count=Count("test_selections")).exclude(test_count=1).exists():
        raise IrreversibleError("The old schema cannot represent this batch analysis test selection.")
    selected = selections.filter(job_id=OuterRef("pk")).order_by()
    picked_jobs.update(
        test_id=Subquery(selected.values("test_id")[:1]),
        test_name=Subquery(selected.values("test_name")[:1]),
    )
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    dependencies = [
        ("algorithms", "0016_model_weights_validation"),
    ]

    operations = [
        migrations.AddField(
            model_name="batchanalysisrun", name="all_tests", field=models.BooleanField(default=True),
        ),
        migrations.CreateModel(
            name="BatchAnalysisTestSelection",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("test_name", models.TextField()),
                ("job", models.ForeignKey(on_delete=models.CASCADE, related_name="test_selections", to="algorithms.batchanalysisrun")),
                ("test", models.ForeignKey(on_delete=models.PROTECT, to="devices.testdefinition")),
            ],
            options={
                "db_table": "batch_analysis_test_selections",
                "ordering": ["test_name", "test_id"],
                "constraints": [models.UniqueConstraint(fields=["job", "test"], name="batch_analysis_test_unique")],
            },
        ),
        migrations.AddField(
            model_name="batchanalysisrun", name="tests",
            field=models.ManyToManyField(related_name="analysis_jobs", through="algorithms.BatchAnalysisTestSelection", to="devices.testdefinition"),
        ),
        migrations.RunPython(save_existing_selections, restore_single_selections),
        migrations.RemoveField(model_name="batchanalysisrun", name="test"),
        migrations.RemoveField(model_name="batchanalysisrun", name="test_name"),
    ]
