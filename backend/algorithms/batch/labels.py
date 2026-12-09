from django.db.models import F, OuterRef, Subquery, TextField, Value
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Coalesce

from algorithms.models import BatchAnalysisTestSelection


def with_task_test_name(tasks):
    selected = BatchAnalysisTestSelection.objects.filter(
        job_id=OuterRef("job_id"), test_id=OuterRef("test_id"),
    ).order_by()
    return tasks.annotate(test_name=Coalesce(
        Subquery(selected.values("test_name")[:1]), F("test__name"), output_field=TextField(),
    ))


def task_section_name():
    return Coalesce(
        KeyTextTransform("name", KeyTransform("section", "analysis__settings_snapshot")),
        F("config__section__name"), Value(""), output_field=TextField(),
    )


def with_task_labels(tasks):
    return with_task_test_name(tasks).annotate(
        serial_number=F("device_run__serial_number"),
        section_name=task_section_name(),
        config_name=Coalesce(
            KeyTextTransform("config_name", "analysis__settings_snapshot"),
            F("config__name"), Value(""), output_field=TextField(),
        ),
    )
