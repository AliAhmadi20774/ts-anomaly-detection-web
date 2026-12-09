from django.core.validators import MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("algorithms", "0017_batch_analysis_test_selections"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="batchanalysisrun", name="batch_analysis_workers_positive",
        ),
        migrations.AlterField(
            model_name="batchanalysisrun", name="max_workers",
            field=models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)]),
        ),
        migrations.RemoveField(model_name="batchanalysisrun", name="max_workers"),
    ]
