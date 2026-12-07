from django.core.exceptions import ValidationError

from algorithms.models import ModelVersion
from algorithms.runtimes.registry import CONFIGURABLE_ALGORITHMS, validate_architecture


def ready_model_versions():
    return ModelVersion.objects.filter(
        algorithm__key__in=CONFIGURABLE_ALGORITHMS,
        weights_validated_at__isnull=False,
        weights__isnull=False,
    )


def validate_version_setup(version: ModelVersion) -> None:
    version.full_clean()
    try:
        validate_architecture(version.algorithm.key, version.architecture_params)
    except ValueError as error:
        raise ValidationError({"architecture_params": str(error)}) from error
    features = version.input_spec["features"]
    if any(len(feature) > 160 for feature in features):
        raise ValidationError({"input_spec": "Feature names must be at most 160 characters."})
    if "sample_rate_hz" not in version.input_spec:
        raise ValidationError({"input_spec": "Specify the model sample rate in Hz."})
    if not version.preprocessing or not any(step["type"] == "window" for step in version.preprocessing["steps"]):
        raise ValidationError({"preprocessing": "Include a window step in the preprocessing recipe."})
