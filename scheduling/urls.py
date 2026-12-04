from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CompOffViewSet,
    EmployeeDayStatusViewSet,
    LeaveViewSet,
    PublicHolidayViewSet,
    RosterGenerateView,
    RosterViewSet,
    WeeklyOffRuleViewSet,
)

router = DefaultRouter()
router.register("weekly-off-rules", WeeklyOffRuleViewSet, basename="weekly-off-rule")
router.register("holidays", PublicHolidayViewSet, basename="holiday")
router.register("leaves", LeaveViewSet, basename="leave")
router.register("comp-offs", CompOffViewSet, basename="comp-off")
router.register("day-statuses", EmployeeDayStatusViewSet, basename="day-status")
router.register("rosters", RosterViewSet, basename="roster")

urlpatterns = [
    path("rosters/generate/", RosterGenerateView.as_view(), name="roster-generate"),
    path("", include(router.urls)),
]
