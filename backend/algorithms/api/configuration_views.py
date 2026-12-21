from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.response import Response
from rest_framework.viewsets import ReadOnlyModelViewSet

from algorithms.api.configuration_serializers import (
    ModelVersionOptionSerializer, SectionModelConfigSerializer, TestSectionReorderSerializer,
    TestSectionScopeSerializer, TestSectionSerializer,
)
from algorithms.models import AnalysisJob, AnalysisJobTask, SectionModelConfig, TestSection
from algorithms.services.model_versions import ready_model_versions
from devices.models import TestDefinition
from devices.permissions import ModelPermissions
from devices.views import ProtectedModelViewSet, StandardPagination


class ConfigurationInUse(APIException):
    status_code = 409
    default_detail = "An analysis for this test is queued or running. Try again after it finishes."
    default_code = "configuration_in_use"


class SectionOrderChanged(APIException):
    status_code = 409
    default_detail = "The section list has changed. Reload the sections before reordering."


def lock_test(test_id):
    definition = get_object_or_404(TestDefinition.objects.select_for_update(), pk=test_id)
    if AnalysisJobTask.objects.filter(
        test=definition, job__status__in=(AnalysisJob.Status.QUEUED, AnalysisJob.Status.RUNNING),
    ).exists():
        raise ConfigurationInUse()
    return definition


class SectionPermissions(ModelPermissions):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and request.user.has_perm("devices.view_testdefinition")


class SectionConfigPermissions(SectionPermissions):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        required = ["algorithms.view_testsection", "algorithms.view_sectionmodelinput"]
        if view.action in ("create", "update", "partial_update"):
            required.extend(("algorithms.view_modelversion", "devices.view_signaldefinition"))
        return request.user.has_perms(required)


class TestSectionViewSet(ProtectedModelViewSet):
    queryset = TestSection.objects.annotate(config_count=Count("model_configs")).order_by("test_id", "position", "id")
    serializer_class = TestSectionSerializer
    permission_classes = [SectionPermissions]
    filterset_fields = ["test"]

    @action(detail=False, methods=["patch"])
    @transaction.atomic
    def reorder(self, request):
        if not request.user.has_perm("algorithms.view_testsection"):
            raise PermissionDenied()
        payload = TestSectionReorderSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        test = lock_test(payload.validated_data["test"])
        current = list(self.get_queryset().filter(test=test))
        if [section.pk for section in current] != payload.validated_data["previous_order"]:
            raise SectionOrderChanged()

        by_id = {section.pk: section for section in current}
        ordered = [by_id[pk] for pk in payload.validated_data["section_ids"]]
        changed = [(section, position) for position, section in enumerate(ordered) if section.position != position]
        if changed:
            # Move changed rows to free temporary slots outside the final range;
            # the database checks uniqueness even during a swap.
            occupied = {section.position for section in current}
            temporary = len(current)
            for section, _ in changed:
                while temporary in occupied:
                    temporary += 1
                section.position = temporary
                temporary += 1
            TestSection.objects.bulk_update([section for section, _ in changed], ["position"])
            for section, position in changed:
                section.position = position
            TestSection.objects.bulk_update([section for section, _ in changed], ["position"])
        return Response(self.get_serializer(ordered, many=True).data)

    @reorder.mapping.get
    def order_snapshot(self, request):
        scope = TestSectionScopeSerializer(data=request.query_params)
        scope.is_valid(raise_exception=True)
        # A single query keeps rows from moving between pages mid-read.
        sections = self.get_queryset().filter(test_id=scope.validated_data["test"])
        return Response(self.get_serializer(sections, many=True).data)

    @transaction.atomic
    def perform_create(self, serializer):
        test = lock_test(serializer.validated_data["test"].pk)
        serializer.save(test=test)

    @transaction.atomic
    def perform_update(self, serializer):
        test = lock_test(serializer.instance.test_id)
        serializer.instance = get_object_or_404(TestSection, pk=serializer.instance.pk)
        serializer.save(test=test)

    @transaction.atomic
    def perform_destroy(self, instance):
        lock_test(instance.test_id)
        super().perform_destroy(get_object_or_404(TestSection, pk=instance.pk))


class SectionModelConfigViewSet(ProtectedModelViewSet):
    queryset = SectionModelConfig.objects.select_related(
        "section__test", "model_version__algorithm",
    ).prefetch_related("inputs__signal")
    serializer_class = SectionModelConfigSerializer
    permission_classes = [SectionConfigPermissions]
    filterset_fields = ["section"]

    @transaction.atomic
    def perform_create(self, serializer):
        section = serializer.validated_data["section"]
        lock_test(section.test_id)
        serializer.save(section=get_object_or_404(TestSection, pk=section.pk))

    @transaction.atomic
    def perform_update(self, serializer):
        lock_test(serializer.instance.section.test_id)
        serializer.instance = get_object_or_404(SectionModelConfig, pk=serializer.instance.pk)
        serializer.save()

    @transaction.atomic
    def perform_destroy(self, instance):
        lock_test(instance.section.test_id)
        super().perform_destroy(get_object_or_404(SectionModelConfig, pk=instance.pk))


class ModelVersionOptionViewSet(ReadOnlyModelViewSet):
    queryset = ready_model_versions().select_related("algorithm")
    serializer_class = ModelVersionOptionSerializer
    permission_classes = [ModelPermissions]
    pagination_class = StandardPagination
