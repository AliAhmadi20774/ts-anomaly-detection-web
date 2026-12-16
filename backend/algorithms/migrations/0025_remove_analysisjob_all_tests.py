from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("algorithms", "0024_rename_analysis_jobs")]

    operations = [migrations.RemoveField(model_name="analysisjob", name="all_tests")]
