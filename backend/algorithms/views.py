import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, transaction
from django.db.models import Count, F, Q
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django_filters.rest_framework import DjangoFilterBackend
from django_filters import rest_framework as filters
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.reverse import reverse
from rest_framework.viewsets import ReadOnlyModelViewSet

from algorithms.inference import AnalysisExecutionError, run_analysis
from algorithms.models import AnalysisRun, SectionModelConfig, WindowResult
from algorithms.permissions import AnalysisPermissions
from devices.permissions import ModelPermissions
from algorithms.serializers import (
    AnalysisRequestSerializer, AnalysisRunDetailSerializer, AnalysisRunSerializer,
    SectionModelConfigSerializer, WindowResultQuerySerializer, WindowResultSerializer,
)
from devices.models import TestRun


logger = logging.getLogger(__name__)


class AnalysisPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 100


class AnalysisRunFilter(filters.FilterSet):
    test_run = filters.UUIDFilter()
    config = filters.UUIDFilter()

    class Meta:
        model = AnalysisRun
        fields = ["test_run", "config", "status"]


@method_decorator([transaction.non_atomic_requests, never_cache], name="dispatch")
class AnalysisRunViewSet(ReadOnlyModelViewSet):
    queryset = AnalysisRun.objects.all()
    serializer_class = AnalysisRunSerializer
    permission_classes = [AnalysisPermissions]
    pagination_class = AnalysisPagination
    parser_classes = [JSONParser]
    filter_backends = [DjangoFilterBackend]
    filterset_class = AnalysisRunFilter

    def get_queryset(self):
        queryset = super().get_queryset().defer("error_message")
        if self.action != "retrieve":
            queryset = queryset.defer("settings_snapshot")
        if self.action == "windows":
            return queryset
        return queryset.annotate(
            config_name=F("settings_snapshot__config_name"),
            section_name=F("settings_snapshot__section__name"),
            window_count=Count("windows"),
            anomaly_count=Count("windows", filter=Q(windows__status=WindowResult.Status.ANOMALY)),
        ).order_by("-started_at", "-id")

    def get_serializer_class(self):
        if self.action == "create":
            return AnalysisRequestSerializer
        return AnalysisRunDetailSerializer if self.action == "retrieve" else AnalysisRunSerializer

    def filter_queryset(self, queryset):
        # Here status refers to a window decision, not the parent execution state.
        return queryset if self.action == "windows" else super().filter_queryset(queryset)

    def create(self, request):
        serializer = self.get_serializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data
            analysis = run_analysis(data["test_run"].pk, data["config"].pk)
        except (TestRun.DoesNotExist, SectionModelConfig.DoesNotExist) as error:
            raise NotFound("The selected test run or configuration no longer exists.") from error
        except DjangoValidationError as error:
            detail = error.message_dict if hasattr(error, "message_dict") else {"non_field_errors": error.messages}
            raise ValidationError(detail) from error
        except AnalysisExecutionError as error:
            # Always return the attempt ID; never expose unhandled exception text.
            if isinstance(error.__cause__, DjangoValidationError):
                return Response({
                    "analysis_id": str(error.analysis_run_id),
                    "detail": "Analysis could not be completed with the selected data and configuration.",
                }, status=400)
            logger.exception("Analysis %s failed.", error.analysis_run_id)
            return Response({"analysis_id": str(error.analysis_run_id), "detail": "Analysis execution failed."}, status=500)
        except DatabaseError:
            logger.exception("Analysis could not be started.")
            return Response({"detail": "Analysis service is temporarily unavailable."}, status=503)

        analysis = self.get_queryset().get(pk=analysis.pk)
        location = reverse("analysis-run-detail", args=[analysis.pk], request=request)
        output = AnalysisRunSerializer(analysis, context=self.get_serializer_context())
        return Response(output.data, status=201, headers={"Location": location})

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


class SectionModelConfigFilter(filters.FilterSet):
    test = filters.UUIDFilter(field_name="section__test_id", required=True)

    class Meta:
        model = SectionModelConfig
        fields = ["test"]


@method_decorator(never_cache, name="dispatch")
class SectionModelConfigViewSet(ReadOnlyModelViewSet):
    """Expose existing selections for a test without managing model files/settings."""

    queryset = SectionModelConfig.objects.select_related("section", "model_version__algorithm").prefetch_related(
        "inputs__signal",
    ).order_by("section__position", "name", "id")
    serializer_class = SectionModelConfigSerializer
    permission_classes = [ModelPermissions]
    pagination_class = AnalysisPagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = SectionModelConfigFilter
