from django.db.models import Count, F, Q
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.decorators import action
from rest_framework.mixins import RetrieveModelMixin
from rest_framework.pagination import PageNumberPagination
from rest_framework.viewsets import GenericViewSet

from algorithms.models import AnalysisRun, WindowResult
from algorithms.permissions import AnalysisPermissions
from algorithms.serializers import AnalysisRunDetailSerializer, WindowResultQuerySerializer, WindowResultSerializer


class AnalysisPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


@method_decorator(never_cache, name="dispatch")
class AnalysisRunViewSet(RetrieveModelMixin, GenericViewSet):
    """Read saved section results from a batch; execution belongs to the batch API."""

    queryset = AnalysisRun.objects.all()
    serializer_class = AnalysisRunDetailSerializer
    permission_classes = [AnalysisPermissions]
    pagination_class = AnalysisPagination

    def get_queryset(self):
        queryset = super().get_queryset().defer("error_message")
        if self.action == "windows":
            return queryset.defer("settings_snapshot")
        return queryset.annotate(
            config_name=F("settings_snapshot__config_name"),
            section_name=F("settings_snapshot__section__name"),
            window_count=Count("windows"),
            anomaly_count=Count("windows", filter=Q(windows__status=WindowResult.Status.ANOMALY)),
        )

    @action(detail=True, methods=["get"])
    def windows(self, request, pk=None):
        analysis = self.get_object()
        query = WindowResultQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        # The reverse manager caches this parent on each row: no per-window queries.
        windows = analysis.windows.all()
        if "status" in query.validated_data:
            windows = windows.filter(status=query.validated_data["status"])
        page = self.paginate_queryset(windows)
        serializer = WindowResultSerializer(page, many=True, context=self.get_serializer_context())
        return self.get_paginated_response(serializer.data)
