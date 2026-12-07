from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("algorithms", "0015_generate_normal_images")]

    operations = [
        migrations.AlterModelOptions(
            name="modelversion",
            options={"ordering": ["algorithm", "version"],
                     "permissions": [("manage_models", "Can register model versions and weights")]},
        ),
        migrations.AddField(
            model_name="modelversion", name="weights_validated_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddConstraint(
            model_name="modelversion",
            constraint=models.CheckConstraint(
                condition=models.Q(weights_validated_at__isnull=True) | models.Q(weights__isnull=False),
                name="model_versions_validation_has_weights",
            ),
        ),
    ]
