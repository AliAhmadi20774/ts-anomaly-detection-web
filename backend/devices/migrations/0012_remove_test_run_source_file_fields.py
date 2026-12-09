from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("devices", "0011_remove_redundant_test_run_device_fields")]

    operations = [
        migrations.RemoveField(model_name="testrun", name="source_file_name"),
        migrations.RemoveField(model_name="testrun", name="source_file_sha256"),
    ]
