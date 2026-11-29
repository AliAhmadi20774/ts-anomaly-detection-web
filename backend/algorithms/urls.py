from rest_framework.routers import SimpleRouter

from algorithms.views import AnalysisRunViewSet
from algorithms.batch_views import BatchAnalysisRunViewSet


router = SimpleRouter()
router.register("analysis-runs", AnalysisRunViewSet, basename="analysis-run")
router.register("batch-analysis-runs", BatchAnalysisRunViewSet, basename="batch-analysis-run")

urlpatterns = router.urls
