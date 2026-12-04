from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .serializers import (
    AssignmentViewSet,
    BrandViewSet,
    CoverageRuleViewSet,
    OperatingCalendarViewSet,
    ProcessViewSet,
    ShiftViewSet,
)

router = DefaultRouter()
router.register("calendars", OperatingCalendarViewSet, basename="calendar")
router.register("brands", BrandViewSet, basename="brand")
router.register("processes", ProcessViewSet, basename="process")
router.register("coverage-rules", CoverageRuleViewSet, basename="coverage-rule")
router.register("shifts", ShiftViewSet, basename="shift")
router.register("assignments", AssignmentViewSet, basename="assignment")

urlpatterns = [path("", include(router.urls))]
