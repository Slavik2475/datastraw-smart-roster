from datetime import date as date_cls

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Employee, Pod
from .serializers_models import EmployeeSerializer, PodSerializer


class PodViewSet(viewsets.ModelViewSet):
    queryset = Pod.objects.select_related("lead_employee").all()
    serializer_class = PodSerializer


class EmployeeViewSet(viewsets.ModelViewSet):
    queryset = Employee.objects.select_related("pod").all()
    serializer_class = EmployeeSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        active = self.request.query_params.get("active")
        if active is not None:
            queryset = queryset.filter(active=active.lower() in ("1", "true", "yes"))
        if self.request.query_params.get("pod"):
            queryset = queryset.filter(pod_id=self.request.query_params["pod"])
        return queryset

    @action(detail=True, methods=["post"])
    def unavailability(self, request, pk=None):
        """POST /api/employees/:id/unavailability/

        Body: {start_date, end_date?, status?: UNAVAILABLE|BLOCKED, note?}
        Removes affected working entries and reports the coverage gaps.
        """
        from scheduling.services.changes import mark_unavailable

        employee = self.get_object()
        try:
            start = date_cls.fromisoformat(str(request.data.get("start_date")))
            end = date_cls.fromisoformat(
                str(request.data.get("end_date") or request.data.get("start_date"))
            )
        except ValueError:
            return Response(
                {"detail": "start_date (and optional end_date) must be YYYY-MM-DD."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        status_value = str(request.data.get("status", "UNAVAILABLE")).upper()
        if status_value not in ("UNAVAILABLE", "BLOCKED"):
            return Response(
                {"detail": "status must be UNAVAILABLE or BLOCKED."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            summary = mark_unavailable(
                employee,
                start,
                end,
                status=status_value,
                note=str(request.data.get("note", "")),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(summary, status=status.HTTP_201_CREATED)
