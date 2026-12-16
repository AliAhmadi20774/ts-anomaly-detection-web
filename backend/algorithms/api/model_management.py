import re

from django.core.exceptions import ValidationError as ModelValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Q
from rest_framework import mixins, serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import GenericViewSet

from algorithms.models import Algorithm, ModelVersion, SectionModelConfig, TestSection
from algorithms.preprocessing.resampling import validate_sample_rate_hz
from algorithms.runtimes.registry import CONFIGURABLE_ALGORITHMS
from algorithms.services.artifacts import register_weights, validate_existing_weights
from algorithms.services.model_versions import validate_version_setup
from devices.views import StandardPagination


SECTION_PATH_PERMISSIONS = ("devices.view_devicetype", "devices.view_testdefinition", "algorithms.view_testsection")
USAGE_PERMISSIONS = (*SECTION_PATH_PERMISSIONS, "algorithms.view_sectionmodelconfig")
MODEL_STATES = {
    "ready": Q(weights_validated_at__isnull=False),
    "needs_validation": Q(weights__isnull=False, weights_validated_at__isnull=True),
    "awaiting_weights": Q(weights__isnull=True),
}


def section_path(section):
    return {
        "id": str(section.pk), "name": section.name,
        "test_id": str(section.test_id), "test_name": section.test.name,
        "device_type_id": str(section.test.device_type_id), "device_type_name": section.test.device_type.name,
    }


class ModelManagementPermissions(BasePermission):
    def has_permission(self, request, view):
        if not request.user.has_perm("algorithms.view_modelversion"):
            return False
        return request.method in ("GET", "HEAD", "OPTIONS") or request.user.has_perm("algorithms.manage_models")


def model_validation_error(error, *, default_field):
    return serializers.ValidationError(error.message_dict if hasattr(error, "error_dict") else {
        default_field: error.messages,
    })


class ModelCatalogMetadataSerializer(serializers.ModelSerializer):
    trained_for_id = serializers.PrimaryKeyRelatedField(
        source="trained_for", queryset=TestSection.objects.all(), allow_null=True, required=False, write_only=True,
    )

    class Meta:
        model = ModelVersion
        fields = ("display_name", "trained_for_id")

    def validate(self, attrs):
        if "trained_for" in attrs and not self.context["request"].user.has_perms(SECTION_PATH_PERMISSIONS):
            raise serializers.ValidationError({"trained_for_id": "You do not have access to test sections."})
        return attrs

    def update(self, instance, validated_data):
        for name, value in validated_data.items():
            setattr(instance, name, value)
        if validated_data:
            instance.save(update_fields=validated_data.keys())
        return instance


class ManagedModelVersionSerializer(ModelCatalogMetadataSerializer):
    algorithm_key = serializers.CharField(source="algorithm.key", read_only=True)
    algorithm_name = serializers.CharField(source="algorithm.name", read_only=True)
    status = serializers.SerializerMethodField()
    trained_for = serializers.SerializerMethodField()
    used_in_count = serializers.SerializerMethodField()

    class Meta:
        model = ModelVersion
        fields = ("id", "algorithm_key", "algorithm_name", "version", "architecture_params", "input_spec",
                  "preprocessing", "status", "display_name", "trained_for_id", "trained_for", "used_in_count")
        extra_kwargs = {"architecture_params": {"required": True},
                        "preprocessing": {"required": True, "allow_null": False}}

    def get_status(self, version):
        if version.algorithm.key not in CONFIGURABLE_ALGORITHMS:
            return "unsupported"
        if version.weights_validated_at is not None:
            return "ready"
        return "needs_validation" if version.weights_id else "awaiting_weights"

    def get_trained_for(self, version):
        if version.trained_for_id and self.context["request"].user.has_perms(SECTION_PATH_PERMISSIONS):
            return section_path(version.trained_for)
        return None

    def get_used_in_count(self, version):
        return getattr(version, "used_in_count", None)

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


class ManagedModelDetailSerializer(ManagedModelVersionSerializer):
    used_in = serializers.SerializerMethodField()

    class Meta(ManagedModelVersionSerializer.Meta):
        fields = (*ManagedModelVersionSerializer.Meta.fields, "used_in")

    def get_used_in(self, version):
        if not self.context["request"].user.has_perms(USAGE_PERMISSIONS):
            return None
        used_sections = version.section_configs.values("section_id")
        return [
            section_path(section) for section in TestSection.objects.filter(pk__in=used_sections)
            .select_related("test__device_type").order_by("test__device_type__name", "test__name", "position", "pk")
        ]


class ModelCatalogFilters(serializers.Serializer):
    search = serializers.CharField(required=False, allow_blank=True, max_length=160)
    device_type = serializers.UUIDField(required=False)
    test = serializers.UUIDField(required=False)
    section = serializers.UUIDField(required=False)
    status = serializers.ChoiceField(choices=(*MODEL_STATES, "unsupported"), required=False)
    usage = serializers.ChoiceField(choices=("assigned", "unassigned"), required=False)
    algorithm = serializers.CharField(required=False, max_length=64)
    sample_rate_hz = serializers.FloatField(required=False)

    def validate_sample_rate_hz(self, rate):
        try:
            validate_sample_rate_hz(rate, name="Sample rate")
        except ValueError as error:
            raise serializers.ValidationError(str(error)) from error
        return rate


class WeightsUploadSerializer(serializers.Serializer):
    file = serializers.FileField()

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

    def get_queryset(self):
        queryset = super().get_queryset().select_related("trained_for__test__device_type")
        if self.action in ("list", "retrieve", "metadata") and self.request.user.has_perms(USAGE_PERMISSIONS):
            queryset = queryset.annotate(used_in_count=Count("section_configs__section_id", distinct=True))
        return queryset

    def get_serializer_class(self):
        if self.action in ("retrieve", "metadata"):
            return ManagedModelDetailSerializer
        return super().get_serializer_class()

    def filter_queryset(self, queryset):
        if self.action != "list":
            return queryset
        form = ModelCatalogFilters(data=self.request.query_params)
        form.is_valid(raise_exception=True)
        filters = form.validated_data
        matches = SectionModelConfig.objects.filter(model_version_id=OuterRef("pk"))
        scope = {
            lookup: filters[key] for key, lookup in (
                ("device_type", "section__test__device_type_id"), ("test", "section__test_id"), ("section", "section_id"),
            ) if key in filters
        }
        usage = filters.get("usage")
        if scope or usage:
            if not self.request.user.has_perms(USAGE_PERMISSIONS):
                self.permission_denied(self.request)
            if scope:
                queryset = queryset.filter(Exists(matches.filter(**scope)))
            if usage:
                queryset = queryset.filter(Exists(matches) if usage == "assigned" else ~Exists(matches))
        if search := filters.get("search"):
            query = Q(display_name__icontains=search) | Q(algorithm__name__icontains=search) | Q(
                input_spec__features__icontains=search,
            )
            if version := re.fullmatch(r"v?([0-9]{1,10})", search, re.IGNORECASE):
                query |= Q(version=int(version[1]))
            queryset = queryset.filter(query)
        if model_status := filters.get("status"):
            supported = Q(algorithm__key__in=CONFIGURABLE_ALGORITHMS)
            queryset = queryset.filter(~supported if model_status == "unsupported" else supported & MODEL_STATES[model_status])
        if algorithm := filters.get("algorithm"):
            queryset = queryset.filter(algorithm__key=algorithm)
        if "sample_rate_hz" in filters:
            queryset = queryset.filter(input_spec__sample_rate_hz=filters["sample_rate_hz"])
        return queryset

    @action(detail=False, methods=["get"])
    def algorithms(self, request):
        rows = Algorithm.objects.filter(model_versions__isnull=False).values("key", "name").distinct().order_by("name", "key")
        return Response(list(rows))

    @action(detail=True, methods=["patch"])
    def metadata(self, request, pk=None):
        serializer = ModelCatalogMetadataSerializer(
            self.get_object(), data=request.data, partial=True, context=self.get_serializer_context(),
        )
        serializer.is_valid(raise_exception=True)
        version = serializer.save()
        return Response(self.get_serializer(version).data)

    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser])
    def weights(self, request, pk=None):
        version = self.get_object()
        if version.algorithm.key not in CONFIGURABLE_ALGORITHMS:
            raise serializers.ValidationError({"file": "This algorithm is not supported for model registration."})
        upload = WeightsUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        try:
            register_weights(version.pk, upload.validated_data["file"], validate=True)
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
