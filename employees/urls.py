from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import EmployeeViewSet, PodViewSet

router = DefaultRouter()
router.register("pods", PodViewSet, basename="pod")
router.register("employees", EmployeeViewSet, basename="employee")

urlpatterns = [path("", include(router.urls))]
