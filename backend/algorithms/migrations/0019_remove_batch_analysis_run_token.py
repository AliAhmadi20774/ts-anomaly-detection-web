from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("algorithms", "0018_remove_batch_analysis_max_workers"),
    ]

    operations = [
        migrations.RemoveField(model_name="batchanalysisrun", name="run_token"),
    ]
