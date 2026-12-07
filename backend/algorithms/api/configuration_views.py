from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import APIException
from rest_framework.viewsets import ReadOnlyModelViewSet

from algorithms.api.configuration_serializers import (
    ModelVersionOptionSerializer, SectionModelConfigSerializer, TestSectionSerializer,
)
from algorithms.models import BatchAnalysisRun, BatchAnalysisTask, SectionModelConfig, TestSection
from algorithms.services.model_versions import ready_model_versions
from devices.models import TestDefinition
from devices.permissions import ModelPermissions
from devices.views import ProtectedModelViewSet, StandardPagination


class ConfigurationInUse(APIException):
    status_code = 409
    default_detail = "An analysis for this test is queued or running. Try again after it finishes."
    default_code = "configuration_in_use"


def lock_test(test_id):
    definition = get_object_or_404(TestDefinition.objects.select_for_update(), pk=test_id)
    if BatchAnalysisTask.objects.filter(
        test=definition, job__status__in=(BatchAnalysisRun.Status.QUEUED, BatchAnalysisRun.Status.RUNNING),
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
