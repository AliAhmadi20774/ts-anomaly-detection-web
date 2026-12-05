from django.db import migrations, models


def preserve_previous_image_requests(apps, schema_editor):
    runs = apps.get_model("algorithms", "BatchAnalysisRun")
    runs.objects.using(schema_editor.connection.alias).filter(generate_images=True).update(generate_normal_images=True)


class Migration(migrations.Migration):
    dependencies = [("algorithms", "0014_optional_images")]

    operations = [
        migrations.AddField(
            model_name="batchanalysisrun", name="generate_normal_images",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(preserve_previous_image_requests, migrations.RunPython.noop),
    ]
