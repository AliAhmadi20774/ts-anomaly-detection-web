import logging

from django.contrib.postgres.expressions import ArraySubquery
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.http import FileResponse
from django.utils.decorators import method_decorator
from django.utils.text import get_valid_filename
from django.views.decorators.cache import never_cache
from django_filters import rest_framework as filters
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework import serializers
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.reverse import reverse
from rest_framework.viewsets import ReadOnlyModelViewSet

from algorithms.api.analysis_job_serializers import (
    AnalysisJobItemsQuerySerializer, AnalysisJobOptionsQuerySerializer, AnalysisJobRequestSerializer,
    AnalysisJobSerializer, AnalysisJobSerialsQuerySerializer, AnalysisJobTaskSerializer,
)
from algorithms.api.pagination import AnalysisPagination
from algorithms.api.permissions import AnalysisJobPermissions
from algorithms.analysis_jobs.execution import batch_test_definitions
from algorithms.analysis_jobs.jobs import AnalysisAlreadyRunning, create_batch_job
from algorithms.analysis_jobs.labels import task_section_name, with_task_labels, with_task_test_name
from algorithms.analysis_jobs.reports import report_serials, serial_report, serial_summaries
from algorithms.models import AnalysisJobDeviceSelection, AnalysisJob


logger = logging.getLogger(__name__)


class AnalysisJobFilter(filters.FilterSet):
    batch = filters.UUIDFilter(method="filter_batch", required=True)

    class Meta:
        model = AnalysisJob
        fields = ["batch"]

    def filter_batch(self, queryset, name, value):
        selections = AnalysisJobDeviceSelection.objects.filter(job_id=OuterRef("pk"))
        return queryset.filter(
            Exists(selections.filter(device_run__batch_id=value)),
            ~Exists(selections.exclude(device_run__batch_id=value)),
        )


@method_decorator([transaction.non_atomic_requests, never_cache], name="dispatch")
class AnalysisJobViewSet(ReadOnlyModelViewSet):
    queryset = AnalysisJob.objects.all()
    serializer_class = AnalysisJobSerializer
    permission_classes = [AnalysisJobPermissions]
    parser_classes = [JSONParser]
    pagination_class = AnalysisPagination
    filter_backends = [DjangoFilterBackend]
    filterset_class = AnalysisJobFilter

    def get_queryset(self):
        batches = AnalysisJobDeviceSelection.objects.filter(job_id=OuterRef("pk")).order_by(
            "device_run__batch_id",
        ).values("device_run__batch_id").distinct()
        return super().get_queryset().annotate(
            batch_ids=ArraySubquery(batches[:2]),
            total_count=Count("items"),
            completed_count=Count("items", filter=~Q(items__status__in=["pending", "running"])),
            failed_count=Count("items", filter=Q(items__status__in=["failed", "interrupted"])),
            skipped_count=Count("items", filter=Q(items__status__in=["missing_test", "unconfigured"])),
        ).prefetch_related("test_selections").order_by("-created_at", "-id")

    def filter_queryset(self, queryset):
        return super().filter_queryset(queryset) if self.action == "list" else queryset

    def create(self, request):
        serializer = AnalysisJobRequestSerializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data
            job = create_batch_job(
                data["batch"].pk, data.get("tests"), request.user,
                generate_images=data["generate_images"], generate_normal_images=data["generate_normal_images"],
            )
        except AnalysisAlreadyRunning as error:
            return Response({"detail": str(error), "job_id": str(error.job_id)}, status=409)
        except DjangoValidationError as error:
            raise ValidationError(getattr(error, "message_dict", {"tests": error.messages})) from error
        except DatabaseError:
            logger.exception("Batch analysis could not be queued.")
            return Response({"detail": "Batch analysis service is temporarily unavailable."}, status=503)
        output = self.get_serializer(self.get_queryset().get(pk=job.pk))
        return Response(output.data, status=202, headers={
            "Location": reverse("analysis-job-detail", args=[job.pk], request=request),
        })

    @action(detail=False, methods=["get"])
    def options(self, request):
        query = AnalysisJobOptionsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        tests = batch_test_definitions(query.validated_data["batch"]).order_by("name", "id").values("id", "name")
        return Response({"tests": list(tests)})

    @action(detail=True, methods=["get"])
    def items(self, request, pk=None):
        job = self.get_object()
        query = AnalysisJobItemsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        items = with_task_labels(job.items.all()).select_related("analysis").defer(
            "analysis__settings_snapshot", "analysis__error_message",
        ).annotate(
            window_count=Count("analysis__windows"),
            anomaly_count=Count("analysis__windows", filter=Q(analysis__windows__status="anomaly")),
        ).order_by("position")
        data = query.validated_data
        if "search" in data:
            items = items.filter(serial_number__icontains=data["search"])
        decision = data.get("decision")
        scored = Q(status="succeeded", window_count__gt=0)
        normal = scored & Q(anomaly_count=0)
        if decision == "anomaly":
            items = items.filter(status="succeeded", anomaly_count__gt=0)
        elif decision == "normal":
            items = items.filter(normal)
        elif decision == "unassessed":
            items = items.exclude(scored)
        elif decision == "needs_review":
            items = items.exclude(normal)
        page = self.paginate_queryset(items)
        output = AnalysisJobTaskSerializer(page, many=True)
        return self.get_paginated_response(output.data)

    @action(detail=True, methods=["get"])
    def serials(self, request, pk=None):
        job = self.get_object()
        serials = report_serials(job, sort=request.query_params.get("sort", "serial"))
        summary = serials.aggregate(
            total=Count("pk"), anomaly=Count("pk", filter=Q(decision="anomaly")),
            normal=Count("pk", filter=Q(decision="normal")), unassessed=Count("pk", filter=Q(decision="unassessed")),
        )
        query = AnalysisJobSerialsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        if search := query.validated_data.get("search"):
            matches = with_task_test_name(job.items.all()).alias(section_name=task_section_name()).filter(
                Q(test_name__icontains=search) | Q(section_name__icontains=search),
            ).values("device_run_id")
            serials = serials.filter(Q(serial_number__icontains=search) | Q(pk__in=matches))
        decision = query.validated_data.get("decision")
        if decision == "needs_review":
            serials = serials.exclude(decision="normal")
        elif decision:
            serials = serials.filter(decision=decision)
        if request.query_params.get("test"):
            test_id = serializers.UUIDField().run_validation(request.query_params["test"])
            serials = serials.filter(pk__in=job.items.filter(test_id=test_id).values("device_run_id"))
        if query.validated_data["all_rows"]:
            rows = serial_summaries(job, serials)
            output = Response({"count": len(rows), "next": None, "previous": None, "results": rows})
        else:
            page = self.paginate_queryset(serials)
            output = self.get_paginated_response(serial_summaries(job, page))
        output.data["summary"] = summary
        output.data["tests"] = list(
            with_task_test_name(job.items.all()).order_by("test_name", "test_id").values("test_id", "test_name").distinct(),
        )
        return output

    @action(detail=True, methods=["get"])
    def report(self, request, pk=None):
        job = self.get_object()
        device_run_id = serializers.UUIDField().run_validation(request.query_params.get("device_run"))
        result = serial_report(job, device_run_id)
        if result is None:
            raise NotFound("This serial does not belong to the selected batch analysis.")
        return Response(result)

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        """Generate one serial's download on demand, without persisting a report."""
        from algorithms.analysis_jobs.pdf import build_serial_pdf

        job = self.get_object()
        device_run_id = serializers.UUIDField().run_validation(request.query_params.get("device_run"))
        result = build_serial_pdf(job, device_run_id)
        if result is None:
            raise NotFound("This serial does not belong to the selected batch analysis.")
        serial, content = result
        filename = get_valid_filename(f"{serial}-anomaly-report")[:180] + ".pdf"
        response = FileResponse(content, content_type="application/pdf", as_attachment=True, filename=filename)
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @action(detail=True, methods=["get"])
    def image(self, request, pk=None):
        """Serve only a saved image belonging to this job, with report permissions."""
        job = self.get_object()
        analysis_id = serializers.UUIDField().run_validation(request.query_params.get("analysis"))
        task = with_task_labels(job.items.all()).select_related("analysis").filter(
            analysis__pk=analysis_id, analysis__status="succeeded",
        ).first()
        if task is None or not task.analysis.image:
            raise NotFound("This image is unavailable for the selected batch analysis.")
        try:
            content = task.analysis.image.open("rb")
        except FileNotFoundError as error:
            raise NotFound("This image is no longer available.") from error
        filename = get_valid_filename(f"{task.serial_number}-{task.test_name}-{task.section_name}-{task.config_name}")[:180] + ".png"
        response = FileResponse(content, content_type="image/png", as_attachment=request.query_params.get("download") == "1",
                                filename=filename)
        response["X-Content-Type-Options"] = "nosniff"
        return response
