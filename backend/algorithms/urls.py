from rest_framework.routers import SimpleRouter

from algorithms.api.analysis_views import AnalysisRunViewSet
from algorithms.api.batch_views import BatchAnalysisRunViewSet
from algorithms.api.configuration_views import (
    ModelVersionOptionViewSet, SectionModelConfigViewSet, TestSectionViewSet,
)
from algorithms.api.model_management import ManagedModelVersionViewSet


router = SimpleRouter()
router.register("analysis-runs", AnalysisRunViewSet, basename="analysis-run")
router.register("batch-analysis-runs", BatchAnalysisRunViewSet, basename="batch-analysis-run")
router.register("test-sections", TestSectionViewSet, basename="test-section")
router.register("section-configurations", SectionModelConfigViewSet, basename="section-configuration")
router.register("model-versions", ModelVersionOptionViewSet, basename="model-version")
router.register("managed-models", ManagedModelVersionViewSet, basename="managed-model")

urlpatterns = router.urls
