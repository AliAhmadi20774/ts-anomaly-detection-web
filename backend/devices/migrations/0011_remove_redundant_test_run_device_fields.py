from django.core.validators import RegexValidator
from django.db import migrations, models
from django.db.models import F, OuterRef, Subquery


def verify_device_fields(apps, schema_editor):
    runs = apps.get_model("devices", "TestRun").objects.using(schema_editor.connection.alias)
    if runs.exclude(
        device_type_id=F("device_run__device_type_id"),
        device_serial_number=F("device_run__serial_number"),
    ).exists():
        raise RuntimeError("Some test runs have a different device type or serial number from their device run.")


def restore_device_fields(apps, schema_editor):
    alias = schema_editor.connection.alias
    devices = apps.get_model("devices", "DeviceRun").objects.using(alias).filter(pk=OuterRef("device_run_id"))
    apps.get_model("devices", "TestRun").objects.using(alias).update(
        device_type_id=Subquery(devices.values("device_type_id")),
        device_serial_number=Subquery(devices.values("serial_number")),
    )
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    dependencies = [("devices", "0010_allow_repeated_dat_imports")]

    operations = [
        migrations.RemoveConstraint(model_name="testrun", name="test_runs_serial_not_blank"),
        migrations.AlterField(
            model_name="testrun",
            name="device_type",
            field=models.ForeignKey(
                editable=False, null=True, on_delete=models.PROTECT, related_name="runs", to="devices.devicetype",
            ),
        ),
        migrations.AlterField(
            model_name="testrun",
            name="device_serial_number",
            field=models.CharField(
                max_length=128, null=True, validators=[RegexValidator(r"\S", "Enter a device serial number.")],
            ),
        ),
        migrations.RunPython(verify_device_fields, restore_device_fields),
        migrations.RemoveField(model_name="testrun", name="device_serial_number"),
        migrations.RemoveField(model_name="testrun", name="device_type"),
    ]
