import algorithms.validators
from django.db import migrations, models


def check_recorded_rates(apps, schema_editor):
    runs = apps.get_model("algorithms", "AnalysisRun").objects.using(schema_editor.connection.alias)
    if runs.exclude(source_sample_rate_hz=models.F("test_run__sample_rate_hz")).exists():
        raise RuntimeError("Some analyses use a different sample rate than their test run; review them before removing the saved rate.")


def restore_recorded_rates(apps, schema_editor):
    alias = schema_editor.connection.alias
    runs = apps.get_model("algorithms", "AnalysisRun").objects.using(alias)
    rate = apps.get_model("devices", "TestRun").objects.using(alias).filter(pk=models.OuterRef("test_run_id"))
    runs.update(source_sample_rate_hz=models.Subquery(rate.values("sample_rate_hz")[:1]))


class Migration(migrations.Migration):
    dependencies = [
        ("algorithms", "0020_remove_batch_analysis_task_labels"),
    ]

    operations = [
        migrations.RemoveConstraint(model_name="analysisrun", name="analysis_runs_rate_positive"),
        migrations.AlterField(
            model_name="analysisrun",
            name="source_sample_rate_hz",
            field=models.FloatField(null=True, validators=[algorithms.validators.PositiveFiniteValidator()]),
        ),
        migrations.RunPython(check_recorded_rates, restore_recorded_rates),
        migrations.RemoveField(model_name="analysisrun", name="source_sample_rate_hz"),
    ]
