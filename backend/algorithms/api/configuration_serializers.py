from django.core.exceptions import ValidationError
from django.db.models import Max
from rest_framework import serializers

from algorithms.models import ModelVersion, SectionModelConfig, SectionModelInput, TestSection
from algorithms.preprocessing.resampling import resampling_ratio
from algorithms.runtimes.registry import CONFIGURABLE_ALGORITHMS
from algorithms.services.loading import validate_registered_checkpoint
from algorithms.services.model_versions import ready_model_versions
from devices.models import SignalDefinition


def clean_model(instance):
    try:
        instance.full_clean()
    except ValidationError as error:
        raise serializers.ValidationError(error.message_dict) from error


def window_error(section, version, stride):
    if not version.weights_id or not version.preprocessing:
        return "Select a model with registered weights and configured preprocessing."
    steps = version.preprocessing["steps"]
    window = next((step for step in steps if step["type"] == "window"), None)
    if window is None:
        return "Select a model with a configured window."
    length = section.end_sample - section.start_sample
    source_rate = section.test.sample_rate_hz
    target_rate = version.input_spec.get("sample_rate_hz")
    if any(step["type"] == "resample" for step in steps):
        try:
            ratio = resampling_ratio(source_sample_rate_hz=source_rate, target_sample_rate_hz=target_rate)
        except ValueError as error:
            return str(error)
        length = (length - 1) // ratio + 1
    elif target_rate is not None and source_rate != target_rate:
        return "The test sample rate must match the model when resampling is disabled."
    if length < window["size"]:
        return f"The section needs at least {window['size']} processed samples."
    if window["tail"] == "reject" and (length - window["size"]) % stride:
        return "The processed samples must fit the window and stride without an incomplete tail."
    return None


class ModelVersionOptionSerializer(serializers.ModelSerializer):
    algorithm_key = serializers.CharField(source="algorithm.key")
    algorithm_name = serializers.CharField(source="algorithm.name")
    features = serializers.JSONField(source="input_spec.features")

    class Meta:
        model = ModelVersion
        fields = ("id", "algorithm_key", "algorithm_name", "version", "display_name", "features")


class TestSectionSerializer(serializers.ModelSerializer):
    position = serializers.IntegerField(min_value=0, required=False)
    configuration_count = serializers.SerializerMethodField()

    def get_configuration_count(self, section):
        if hasattr(section, "config_count"):
            return section.config_count
        return section.model_configs.count()

    class Meta:
        model = TestSection
        fields = ("id", "test", "name", "position", "start_sample", "end_sample", "configuration_count")
        validators = []

    def validate_test(self, value):
        if self.instance and value.pk != self.instance.test_id:
            raise serializers.ValidationError("The section cannot be moved to another test.")
        return value

    def create(self, validated_data):
        if "position" not in validated_data:
            last = TestSection.objects.filter(test=validated_data["test"]).aggregate(last=Max("position"))["last"]
            validated_data["position"] = 0 if last is None else last + 1
        section = TestSection(**validated_data)
        clean_model(section)
        section.save()
        return section

    def update(self, instance, validated_data):
        old_bounds = (instance.start_sample, instance.end_sample)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        clean_model(instance)
        if old_bounds != (instance.start_sample, instance.end_sample):
            for config in instance.model_configs.select_related("model_version"):
                clean_model(config.model_version)
                if error := window_error(instance, config.model_version, config.stride):
                    raise serializers.ValidationError({"end_sample": f"{config.name}: {error}"})
        instance.save()
        return instance


class TestSectionScopeSerializer(serializers.Serializer):
    test = serializers.UUIDField()


class TestSectionReorderSerializer(TestSectionScopeSerializer):
    previous_order = serializers.ListField(child=serializers.UUIDField())
    section_ids = serializers.ListField(child=serializers.UUIDField())

    def validate(self, attrs):
        previous = attrs["previous_order"]
        requested = attrs["section_ids"]
        if len(set(requested)) != len(requested) or len(set(previous)) != len(previous) or set(previous) != set(requested):
            raise serializers.ValidationError({"section_ids": "Provide the same section IDs exactly once in both lists."})
        return attrs


class SignalBindingSerializer(serializers.ModelSerializer):
    signal = serializers.PrimaryKeyRelatedField(queryset=SignalDefinition.objects.all())
    signal_name = serializers.CharField(source="signal.name", read_only=True)

    class Meta:
        model = SectionModelInput
        fields = ("feature_name", "signal", "signal_name")


class SectionModelConfigSerializer(serializers.ModelSerializer):
    inputs = SignalBindingSerializer(many=True)
    model_label = serializers.CharField(source="model_version", read_only=True)
    model_features = serializers.JSONField(source="model_version.input_spec.features", read_only=True)

    class Meta:
        model = SectionModelConfig
        fields = (
            "id", "section", "name", "model_version", "model_label", "model_features", "threshold",
            "critical_threshold", "stride", "batch_size", "inference_params", "inputs",
        )
        validators = []

    def validate_section(self, value):
        if self.instance and value.pk != self.instance.section_id:
            raise serializers.ValidationError("The configuration cannot be moved to another section.")
        return value

    def create(self, validated_data):
        return self._save_config(SectionModelConfig(), validated_data)

    def update(self, instance, validated_data):
        return self._save_config(instance, validated_data)

    def _save_config(self, config, fields):
        inputs = fields.pop("inputs", None)
        previous_version = config.model_version_id
        for field, value in fields.items():
            setattr(config, field, value)
        version = config.model_version
        clean_model(version)
        clean_model(config)
        if version.algorithm.key not in CONFIGURABLE_ALGORITHMS:
            raise serializers.ValidationError({"model_version": "This algorithm cannot be configured."})
        if previous_version != version.pk and not ready_model_versions().filter(pk=version.pk).exists():
            raise serializers.ValidationError({"model_version": "Select a ready model version with validated weights."})
        if error := window_error(config.section, version, config.stride):
            raise serializers.ValidationError({"model_version": error})

        features = version.input_spec["features"]
        if inputs is None:
            if previous_version != version.pk:
                raise serializers.ValidationError({"inputs": "Bind each input of the new model version."})
            bindings = dict(config.inputs.values_list("feature_name", "signal"))
        else:
            if any("feature_name" not in item or "signal" not in item for item in inputs):
                raise serializers.ValidationError({"inputs": "Each binding needs a feature and a signal."})
            bindings = {item["feature_name"]: item["signal"].pk for item in inputs}
            if len(inputs) != len(bindings):
                raise serializers.ValidationError({"inputs": "Select exactly one signal per feature."})
        if set(bindings) != set(features):
            raise serializers.ValidationError({"inputs": "Select one signal for each model input feature."})
        signal_ids = set(bindings.values())
        if SignalDefinition.objects.filter(test_id=config.section.test_id, pk__in=signal_ids).count() != len(signal_ids):
            raise serializers.ValidationError({"inputs": "Input signals must belong to the same test as the section."})

        if previous_version != version.pk:
            try:
                validate_registered_checkpoint(version)
            except ValidationError as error:
                raise serializers.ValidationError({"model_version": error.messages}) from error
        config.save()
        if inputs is not None:
            config.inputs.exclude(feature_name__in=features).delete()
            for feature in features:
                config.inputs.update_or_create(feature_name=feature, defaults={"signal_id": bindings[feature]})
        return config
