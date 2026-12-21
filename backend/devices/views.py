from django.db import transaction
from django.db.models import F
from django.db.models.deletion import ProtectedError
from django.db.models.functions import Lower
from django_filters.rest_framework import DjangoFilterBackend
from django_filters import rest_framework as filters
from rest_framework.exceptions import APIException
from rest_framework.filters import SearchFilter
from rest_framework.generics import get_object_or_404
from rest_framework.pagination import PageNumberPagination
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet
from rest_framework.decorators import action
from rest_framework.response import Response

from devices.models import DeviceType, MeasurementBatch, SignalDefinition, SignalTrace, TestDefinition, TestRun
from devices.permissions import ModelPermissions, TestRunPermissions
from devices.serializers import (
    DeviceTypeSerializer,
    SignalDefinitionSerializer,
    MeasurementBatchSerializer,
    TestDefinitionSerializer,
    TestRunSerializer,
    TestRunListSerializer,
)


class StandardPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class RecordInUse(APIException):
    status_code = 409
    default_detail = "Remove dependent records before deleting this item."
    default_code = "definition_in_use"


class ProtectedModelViewSet(ModelViewSet):
    permission_classes = [ModelPermissions]
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    search_fields = ["name"]

    def perform_destroy(self, instance) -> None:
        try:
            instance.delete()
        except ProtectedError as error:
            raise RecordInUse() from error


class DeviceTypeViewSet(ProtectedModelViewSet):
    queryset = DeviceType.objects.all()
    serializer_class = DeviceTypeSerializer


class TestDefinitionFilter(filters.FilterSet):
    name = filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = TestDefinition
        fields = ["device_type", "name"]


class TestDefinitionViewSet(ProtectedModelViewSet):
    queryset = TestDefinition.objects.select_related("device_type")
    serializer_class = TestDefinitionSerializer
    filterset_class = TestDefinitionFilter
    search_fields = ["name", "device_type__name"]


class SignalDefinitionFilter(filters.FilterSet):
    device_type = filters.ModelChoiceFilter(
        field_name="test__device_type", queryset=DeviceType.objects.all(),
    )
    name = filters.CharFilter(lookup_expr="icontains")

    class Meta:
        model = SignalDefinition
        fields = ["device_type", "test", "name"]


class SignalDefinitionViewSet(ProtectedModelViewSet):
    queryset = SignalDefinition.objects.select_related("test__device_type").order_by(
        Lower("test__device_type__name"), Lower("test__name"), Lower("name"), "id",
    )
    serializer_class = SignalDefinitionSerializer
    filterset_class = SignalDefinitionFilter
    search_fields = ["name", "test__name", "test__device_type__name"]


class MeasurementBatchFilter(filters.FilterSet):
    device_type = filters.ModelChoiceFilter(
        field_name="devices__device_type", queryset=DeviceType.objects.all(), distinct=True,
    )

    class Meta:
        model = MeasurementBatch
        fields = ["device_type"]


class MeasurementBatchViewSet(ReadOnlyModelViewSet):
    queryset = MeasurementBatch.objects.select_related("recorded_by").prefetch_related(
        "devices__device_type", "devices__test_runs__test",
    )
    serializer_class = MeasurementBatchSerializer
    permission_classes = [ModelPermissions]
    pagination_class = StandardPagination
    filter_backends = [DjangoFilterBackend, SearchFilter]
    filterset_class = MeasurementBatchFilter
    search_fields = ["devices__serial_number"]


class TestRunFilter(filters.FilterSet):
    device_type = filters.ModelChoiceFilter(
        field_name="device_run__device_type", queryset=DeviceType.objects.all(),
    )

    class Meta:
        model = TestRun
        fields = ["test", "device_type"]


class TestRunViewSet(ProtectedModelViewSet):
    queryset = TestRun.objects.select_related("test", "device_run__batch", "device_run__device_type")
    serializer_class = TestRunSerializer
    permission_classes = [TestRunPermissions]
    filterset_class = TestRunFilter
    search_fields = ["device_run__serial_number", "test__name", "device_run__device_type__name"]

    def get_serializer_class(self):
        return TestRunListSerializer if self.action == "list" else TestRunSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        return queryset.defer("flat_result_data") if self.action in {"list", "signals", "signal_samples"} else queryset

    def perform_create(self, serializer) -> None:
        serializer.save(recorded_by=self.request.user)

    def perform_destroy(self, instance) -> None:
        with transaction.atomic():
            device_run = instance.device_run
            batch = device_run.batch
            super().perform_destroy(instance)
            if not device_run.test_runs.exists():
                super().perform_destroy(device_run)
            if not batch.devices.exists():
                super().perform_destroy(batch)

    @action(detail=True, methods=["get"])
    def signals(self, request, pk=None) -> Response:
        run = self.get_object()
        traces = SignalTrace.objects.filter(test_run=run).annotate(sample_count=F("samples__len")).values_list(
            "pk", "signal_definition__name", "sample_count",
        )
        return Response([
            {"id": str(trace_id), "name": name, "sample_count": sample_count}
            for trace_id, name, sample_count in traces
        ])

    @action(detail=True, methods=["get"], url_path=r"signals/(?P<signal_id>[^/.]+)")
    def signal_samples(self, request, pk=None, signal_id=None) -> Response:
        run = self.get_object()
        trace = get_object_or_404(
            SignalTrace.objects.select_related("signal_definition"), pk=signal_id, test_run=run,
        )
        return Response({"id": str(trace.pk), "name": trace.signal_definition.name, "samples": trace.samples})
