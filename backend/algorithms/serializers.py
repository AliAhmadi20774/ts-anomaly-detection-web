from collections.abc import Mapping
from copy import deepcopy

from rest_framework import serializers

from algorithms.models import AnalysisRun, SectionModelConfig, WindowResult
from devices.models import TestRun


class AnalysisRequestSerializer(serializers.Serializer):
    test_run = serializers.PrimaryKeyRelatedField(
        queryset=TestRun.objects.only("id", "test_id"), pk_field=serializers.UUIDField(),
    )
    config = serializers.PrimaryKeyRelatedField(
        queryset=SectionModelConfig.objects.select_related("section").only("id", "section__test_id"),
        pk_field=serializers.UUIDField(),
    )

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError({name: ["Unexpected field."] for name in sorted(unknown)})
        return super().to_internal_value(data)

    def validate(self, attrs):
        if attrs["test_run"].test_id != attrs["config"].section.test_id:
            raise serializers.ValidationError({"config": "Configuration must belong to this test definition."})
        return attrs


class AnalysisRunSerializer(serializers.ModelSerializer):
    config_name = serializers.CharField(read_only=True)
    section_name = serializers.CharField(read_only=True)
    window_count = serializers.IntegerField(read_only=True)
    anomaly_count = serializers.IntegerField(read_only=True)
    error_message = serializers.SerializerMethodField()

    class Meta:
        model = AnalysisRun
        fields = (
            "id", "test_run", "config", "config_name", "section_name", "model_version", "status", "started_at", "finished_at",
            "threshold", "source_sample_rate_hz", "window_count", "anomaly_count", "error_message",
        )
        read_only_fields = fields

    def get_error_message(self, instance):
        # Storage paths and internal exception diagnostics stay on the server.
        return "Analysis execution failed." if instance.status == AnalysisRun.Status.FAILED else ""


class AnalysisRunDetailSerializer(AnalysisRunSerializer):
    settings_snapshot = serializers.SerializerMethodField()

    class Meta(AnalysisRunSerializer.Meta):
        fields = (*AnalysisRunSerializer.Meta.fields, "settings_snapshot")
        read_only_fields = fields

    def get_settings_snapshot(self, instance):
        snapshot = deepcopy(instance.settings_snapshot)
        snapshot.get("model", {}).pop("weights", None)
        return snapshot


class WindowResultSerializer(serializers.ModelSerializer):
    start_time_s = serializers.FloatField(read_only=True)
    end_time_s = serializers.FloatField(read_only=True)

    class Meta:
        model = WindowResult
        fields = ("id", "start_sample", "end_sample", "start_time_s", "end_time_s", "score", "status")
        read_only_fields = fields


class WindowResultQuerySerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=WindowResult.Status.choices, required=False)


class SectionModelConfigSerializer(serializers.ModelSerializer):
    section_name = serializers.CharField(source="section.name", read_only=True)
    algorithm_name = serializers.CharField(source="model_version.algorithm.name", read_only=True)
    model_version_number = serializers.IntegerField(source="model_version.version", read_only=True)
    signal_names = serializers.SerializerMethodField()

    class Meta:
        model = SectionModelConfig
        fields = ("id", "name", "section_name", "algorithm_name", "model_version_number", "signal_names")
        read_only_fields = fields

    def get_signal_names(self, instance):
        bindings = {item.feature_name: item.signal.name for item in instance.inputs.all()}
        return [bindings[feature] for feature in instance.model_version.input_spec.get("features", []) if feature in bindings]
