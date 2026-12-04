from django.urls import include, path
from rest_framework import serializers, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import AutomationEvent
from .services import is_configured


class AutomationEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AutomationEvent
        fields = [
            "id",
            "kind",
            "payload",
            "target_url",
            "status",
            "attempts",
            "last_error",
            "response",
            "created_at",
        ]


class AutomationEventViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AutomationEvent.objects.all()
    serializer_class = AutomationEventSerializer


class AutomationStatusView(APIView):
    def get(self, request):
        return Response({"n8n_configured": is_configured()})


from rest_framework.routers import DefaultRouter  # noqa: E402

router = DefaultRouter()
router.register("automation-events", AutomationEventViewSet, basename="automation-event")

urlpatterns = [
    path("automation/status/", AutomationStatusView.as_view(), name="automation-status"),
    path("", include(router.urls)),
]
