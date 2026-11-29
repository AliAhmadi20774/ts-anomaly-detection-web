from rest_framework.routers import SimpleRouter

from algorithms.views import AnalysisRunViewSet, SectionModelConfigViewSet


router = SimpleRouter()
router.register("analysis-runs", AnalysisRunViewSet, basename="analysis-run")
router.register("section-model-configs", SectionModelConfigViewSet, basename="section-model-config")

urlpatterns = router.urls
