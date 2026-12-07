from django.core.exceptions import ValidationError as ModelValidationError
from django.db import IntegrityError, transaction
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from algorithms.models import Algorithm, ModelVersion
from algorithms.runtimes.registry import CONFIGURABLE_ALGORITHMS
from algorithms.services.artifacts import register_weights, validate_existing_weights
from algorithms.services.model_versions import validate_version_setup
from devices.views import StandardPagination


class ModelManagementPermissions(BasePermission):
    def has_permission(self, request, view):
        if not request.user.has_perm("algorithms.view_modelversion"):
            return False
        return request.method in ("GET", "HEAD", "OPTIONS") or request.user.has_perm("algorithms.manage_models")


def model_validation_error(error, *, default_field):
    return serializers.ValidationError(error.message_dict if hasattr(error, "error_dict") else {
        default_field: error.messages,
    })


class ManagedModelVersionSerializer(serializers.ModelSerializer):
    algorithm_key = serializers.CharField(source="algorithm.key", read_only=True)
    algorithm_name = serializers.CharField(source="algorithm.name", read_only=True)
    status = serializers.SerializerMethodField()

    class Meta:
        model = ModelVersion
        fields = ("id", "algorithm_key", "algorithm_name", "version", "architecture_params", "input_spec",
                  "preprocessing", "status")
        extra_kwargs = {"architecture_params": {"required": True},
                        "preprocessing": {"required": True, "allow_null": False}}

    def get_status(self, version):
        if version.algorithm.key not in CONFIGURABLE_ALGORITHMS:
            return "unsupported"
        if version.weights_validated_at is not None:
            return "ready"
        return "needs_validation" if version.weights_id else "awaiting_weights"

    def create(self, validated_data):
        algorithm = Algorithm.objects.get(key="lstm_ae")
        version = ModelVersion(algorithm=algorithm, **validated_data)
        duplicate = {"version": "This algorithm already has that version number."}
        if ModelVersion.objects.filter(algorithm=algorithm, version=version.version).exists():
            raise serializers.ValidationError(duplicate)
        try:
            validate_version_setup(version)
        except ModelValidationError as error:
            raise model_validation_error(error, default_field="version") from error
        try:
            with transaction.atomic():
                version.save(force_insert=True)
        except IntegrityError as error:
            constraint = getattr(getattr(error.__cause__, "diag", None), "constraint_name", None)
            if constraint == "model_versions_algorithm_version_unique":
                raise serializers.ValidationError(duplicate) from error
            raise
        return version


class WeightsUploadSerializer(serializers.Serializer):
    file = serializers.FileField()
    device_folder = serializers.RegexField(r"\A[\w-]{1,64}\Z", required=False)

    def validate_file(self, file):
        if file.size > 100 * 1024 * 1024:
            raise serializers.ValidationError("Weights files must be 100 MiB or smaller.")
        return file


class WeightsStorageUnavailable(APIException):
    status_code = 503
    default_detail = "Model storage is unavailable. Try again later."


class ManagedModelVersionViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                                 mixins.RetrieveModelMixin, GenericViewSet):
    queryset = ModelVersion.objects.select_related("algorithm").order_by("algorithm__name", "-version", "id")
    serializer_class = ManagedModelVersionSerializer
    permission_classes = [IsAuthenticated, ModelManagementPermissions]
    pagination_class = StandardPagination

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser])
    def weights(self, request, pk=None):
        version = self.get_object()
        if version.algorithm.key not in CONFIGURABLE_ALGORITHMS:
            raise serializers.ValidationError({"file": "This algorithm is not supported for model registration."})
        upload = WeightsUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        try:
            register_weights(version.pk, upload.validated_data["file"],
                             device_folder=upload.validated_data.get("device_folder"), validate=True)
        except ModelValidationError as error:
            raise model_validation_error(error, default_field="file") from error
        except OSError as error:
            raise WeightsStorageUnavailable() from error
        version.refresh_from_db()
        return Response(self.get_serializer(version).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="validate-weights")
    def validate_weights(self, request, pk=None):
        try:
            version = validate_existing_weights(self.get_object().pk)
        except ModelValidationError as error:
            raise model_validation_error(error, default_field="file") from error
        return Response(self.get_serializer(version).data)
