import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def restore_recorder(apps, schema_editor):
    alias = schema_editor.connection.alias
    devices = apps.get_model("devices", "DeviceRun").objects.using(alias).filter(pk=OuterRef("device_run_id"))
    apps.get_model("devices", "TestRun").objects.using(alias).update(
        recorded_by_id=Subquery(devices.values("batch__recorded_by_id")[:1]),
    )
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    dependencies = [
        ("devices", "0013_remove_test_run_source_indices"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="testrun",
            name="recorded_by",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="test_runs",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, restore_recorder),
        migrations.RemoveField(model_name="testrun", name="recorded_by"),
    ]
