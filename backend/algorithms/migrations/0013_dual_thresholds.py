from django.db import migrations, models

import algorithms.validators


def preserve_existing_decisions(apps, schema_editor):
    configs = apps.get_model("algorithms", "SectionModelConfig")
    configs.objects.using(schema_editor.connection.alias).update(critical_threshold=models.F("threshold"))


class Migration(migrations.Migration):
    dependencies = [("algorithms", "0012_batchanalysisrun_batchanalysistask_and_more")]

    operations = [
        migrations.AddField(
            model_name="sectionmodelconfig", name="critical_threshold",
            field=models.FloatField(null=True, validators=[algorithms.validators.NonNegativeFiniteValidator()]),
        ),
        migrations.AddField(
            model_name="analysisrun", name="critical_threshold",
            field=models.FloatField(blank=True, null=True, validators=[algorithms.validators.NonNegativeFiniteValidator()]),
        ),
        # Existing configurations retain their binary decisions. Old results keep
        # NULL: no second threshold was recorded when those analyses ran.
        migrations.RunPython(preserve_existing_decisions, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="sectionmodelconfig", name="critical_threshold",
            field=models.FloatField(validators=[algorithms.validators.NonNegativeFiniteValidator()]),
        ),
        migrations.AddConstraint(
            model_name="sectionmodelconfig",
            constraint=models.CheckConstraint(
                condition=models.Q(critical_threshold__gte=models.F("threshold"), critical_threshold__lt=float("inf")),
                name="section_configs_critical_order",
            ),
        ),
        migrations.AddConstraint(
            model_name="analysisrun",
            constraint=models.CheckConstraint(
                condition=models.Q(critical_threshold__isnull=True) | models.Q(
                    critical_threshold__gte=models.F("threshold"), critical_threshold__lt=float("inf"),
                ),
                name="analysis_runs_critical_order",
            ),
        ),
    ]
