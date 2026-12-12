from copy import deepcopy

from rest_framework import serializers

from algorithms.models import AnalysisRun, WindowResult


class AnalysisRunDetailSerializer(serializers.ModelSerializer):
    config_name = serializers.CharField(read_only=True)
    section_name = serializers.CharField(read_only=True)
    window_count = serializers.IntegerField(read_only=True)
    anomaly_count = serializers.IntegerField(read_only=True)
    error_message = serializers.SerializerMethodField()
    settings_snapshot = serializers.SerializerMethodField()
    source_sample_rate_hz = serializers.FloatField(source="test_run.sample_rate_hz", read_only=True)

    class Meta:
        model = AnalysisRun
        fields = (
            "id", "test_run", "config", "config_name", "section_name", "model_version", "status", "started_at", "finished_at",
            "threshold", "critical_threshold", "source_sample_rate_hz", "window_count", "anomaly_count", "error_message", "settings_snapshot",
        )
        read_only_fields = fields

    def get_error_message(self, instance):
        # Storage paths and internal exception diagnostics stay on the server.
        return "Analysis execution failed." if instance.status == AnalysisRun.Status.FAILED else ""

    def get_settings_snapshot(self, instance):
        snapshot = deepcopy(instance.settings_snapshot)
        snapshot.get("model", {}).pop("weights", None)
        return snapshot


class WindowResultSerializer(serializers.ModelSerializer):
    start_time_s = serializers.FloatField(read_only=True)
    end_time_s = serializers.FloatField(read_only=True)
    severity = serializers.CharField(read_only=True)

    class Meta:
        model = WindowResult
        fields = ("id", "start_sample", "end_sample", "start_time_s", "end_time_s", "score", "status", "severity")
        read_only_fields = fields


class WindowResultQuerySerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=WindowResult.Status.choices, required=False)
