from django.db import migrations, models
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Coalesce


def restore_task_labels(apps, schema_editor):
    alias = schema_editor.connection.alias

    def records(app, model, **filters):
        return apps.get_model(app, model).objects.using(alias).filter(**filters).order_by()

    def field(query, name):
        return models.Subquery(query.values(name)[:1])

    devices = records("devices", "DeviceRun", pk=models.OuterRef("device_run_id"))
    tests = records("devices", "TestDefinition", pk=models.OuterRef("test_id"))
    selections = records(
        "algorithms", "BatchAnalysisTestSelection",
        job_id=models.OuterRef("job_id"), test_id=models.OuterRef("test_id"),
    )
    configs = records("algorithms", "SectionModelConfig", pk=models.OuterRef("config_id"))
    analyses = records("algorithms", "AnalysisRun", batch_task_id=models.OuterRef("pk")).annotate(
        snapshot_section=KeyTextTransform("name", KeyTransform("section", "settings_snapshot")),
        snapshot_config=KeyTextTransform("config_name", "settings_snapshot"),
    )
    records("algorithms", "BatchAnalysisTask").update(
        serial_number=field(devices, "serial_number"),
        test_name=Coalesce(field(selections, "test_name"), field(tests, "name"), output_field=models.TextField()),
        section_name=Coalesce(
            field(analyses, "snapshot_section"), field(configs, "section__name"), models.Value(""),
            output_field=models.TextField(),
        ),
        config_name=Coalesce(
            field(analyses, "snapshot_config"), field(configs, "name"), models.Value(""),
            output_field=models.TextField(),
        ),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("algorithms", "0019_remove_batch_analysis_run_token"),
    ]

    operations = [
        migrations.AlterField(
            model_name="batchanalysistask", name="serial_number", field=models.CharField(default="", max_length=128),
        ),
        migrations.AlterField(model_name="batchanalysistask", name="test_name", field=models.TextField(default="")),
        migrations.RunPython(migrations.RunPython.noop, restore_task_labels),
        migrations.RemoveField(model_name="batchanalysistask", name="serial_number"),
        migrations.RemoveField(model_name="batchanalysistask", name="test_name"),
        migrations.RemoveField(model_name="batchanalysistask", name="section_name"),
        migrations.RemoveField(model_name="batchanalysistask", name="config_name"),
    ]
