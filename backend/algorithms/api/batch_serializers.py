from collections.abc import Mapping

from rest_framework import serializers

from algorithms.models import BatchAnalysisRun, BatchAnalysisTask, BatchAnalysisTestSelection
from devices.models import MeasurementBatch


class BatchAnalysisRequestSerializer(serializers.Serializer):
    generate_images = serializers.BooleanField(default=True)
    generate_normal_images = serializers.BooleanField(default=False)
    batch = serializers.PrimaryKeyRelatedField(queryset=MeasurementBatch.objects.only("id"), pk_field=serializers.UUIDField())
    tests = serializers.ListField(
        child=serializers.UUIDField(), required=False, allow_null=True, allow_empty=False,
    )

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError({name: ["Unexpected field."] for name in sorted(unknown)})
        return super().to_internal_value(data)


class BatchAnalysisTestSelectionSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="test_id", read_only=True)
    name = serializers.CharField(source="test_name", read_only=True)

    class Meta:
        model = BatchAnalysisTestSelection
        fields = ("id", "name")


class BatchAnalysisRunSerializer(serializers.ModelSerializer):
    tests = BatchAnalysisTestSelectionSerializer(source="test_selections", many=True, read_only=True)
    total_count = serializers.IntegerField(read_only=True)
    completed_count = serializers.IntegerField(read_only=True)
    failed_count = serializers.IntegerField(read_only=True)
    skipped_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = BatchAnalysisRun
        fields = ("id", "batch", "all_tests", "tests", "status", "generate_images", "generate_normal_images",
                  "created_at", "started_at", "finished_at",
                  "total_count", "completed_count", "failed_count", "skipped_count")
        read_only_fields = fields


class BatchAnalysisTaskSerializer(serializers.ModelSerializer):
    serial_number = serializers.CharField(read_only=True)
    test_name = serializers.CharField(read_only=True)
    section_name = serializers.CharField(read_only=True)
    config_name = serializers.CharField(read_only=True)
    analysis_id = serializers.UUIDField(source="analysis.id", read_only=True, default=None)
    threshold = serializers.FloatField(source="analysis.threshold", read_only=True, default=None)
    critical_threshold = serializers.FloatField(source="analysis.critical_threshold", read_only=True, default=None)
    window_count = serializers.IntegerField(read_only=True)
    anomaly_count = serializers.IntegerField(read_only=True)
    decision = serializers.SerializerMethodField()

    class Meta:
        model = BatchAnalysisTask
        fields = ("id", "device_run", "serial_number", "test_name", "section_name", "config_name", "status",
                  "analysis_id", "threshold", "critical_threshold", "window_count", "anomaly_count", "decision", "error_message")
        read_only_fields = fields

    def get_decision(self, instance):
        if instance.status == "succeeded" and instance.window_count > 0:
            return "anomaly" if instance.anomaly_count else "normal"
        return "unassessed"


class BatchAnalysisItemsQuerySerializer(serializers.Serializer):
    search = serializers.CharField(required=False, max_length=128)
    decision = serializers.ChoiceField(choices=["anomaly", "normal", "unassessed", "needs_review"], required=False)


class BatchAnalysisSerialsQuerySerializer(BatchAnalysisItemsQuerySerializer):
    all_rows = serializers.BooleanField(default=False)


class BatchAnalysisOptionsQuerySerializer(serializers.Serializer):
    batch = serializers.PrimaryKeyRelatedField(queryset=MeasurementBatch.objects.only("id"), pk_field=serializers.UUIDField())
