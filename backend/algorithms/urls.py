from rest_framework.routers import SimpleRouter

from algorithms.api.analysis_views import AnalysisRunViewSet
from algorithms.api.batch_views import BatchAnalysisRunViewSet


router = SimpleRouter()
router.register("analysis-runs", AnalysisRunViewSet, basename="analysis-run")
router.register("batch-analysis-runs", BatchAnalysisRunViewSet, basename="batch-analysis-run")

urlpatterns = router.urls
