from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("algorithms", "0013_dual_thresholds")]

    operations = [
        migrations.AddField(
            model_name="batchanalysisrun", name="generate_images",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="analysisrun", name="image",
            field=models.FileField(blank=True, max_length=255, upload_to="analysis-images/%Y/%m/"),
        ),
        migrations.AddField(
            model_name="analysisrun", name="image_error", field=models.BooleanField(default=False),
        ),
    ]
