from rest_framework.routers import SimpleRouter

from algorithms.views import AnalysisRunViewSet


router = SimpleRouter()
router.register("analysis-runs", AnalysisRunViewSet, basename="analysis-run")

urlpatterns = router.urls
