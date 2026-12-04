from django.contrib import admin
from django.urls import include, path

from scheduling.views import HealthView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", HealthView.as_view(), name="health"),
    path("api/", include("employees.urls")),
    path("api/", include("brands.urls")),
    path("api/", include("scheduling.urls")),
    path("api/", include("automation.urls")),
]
