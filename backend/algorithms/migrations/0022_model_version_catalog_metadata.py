import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("algorithms", "0021_remove_analysis_run_source_sample_rate")]

    operations = [
        migrations.AddField(
            model_name="modelversion", name="display_name", field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name="modelversion", name="trained_for",
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="trained_models", to="algorithms.testsection",
            ),
        ),
    ]
