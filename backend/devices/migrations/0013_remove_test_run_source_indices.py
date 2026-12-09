from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("devices", "0012_remove_test_run_source_file_fields")]

    operations = [
        migrations.RemoveField(model_name="testrun", name="source_device_index"),
        migrations.RemoveField(model_name="testrun", name="source_test_index"),
    ]
