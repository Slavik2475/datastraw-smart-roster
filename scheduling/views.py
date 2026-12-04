import csv
from datetime import timedelta

from django.db import connection
from django.db.models import Count, Q
from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from automation.services import (
    analyze_leave_impact,
    analyze_month,
    explain_conflict,
    explain_roster_conflicts,
    notify_roster_generated,
    send_summary,
)
from scheduling.models import (
    CompOff,
    Conflict,
    EmployeeDayStatus,
    Leave,
    PublicHoliday,
    Roster,
    RosterEntry,
    WeeklyOffRule,
)
from scheduling.serializers import (
    CompOffSerializer,
    ConflictSerializer,
    EmployeeDayStatusSerializer,
    LeaveSerializer,
    PublicHolidaySerializer,
    RosterEntrySerializer,
    RosterSerializer,
    WeeklyOffRuleSerializer,
)
from scheduling.services.changes import apply_resolution, suggest_resolutions
from scheduling.services.eligibility import EligibilityContext
from scheduling.services.scheduler import generate_roster
from scheduling.services.validator import validate_roster


class HealthView(APIView):
    """Render health check."""

    def get(self, request):
        try:
            connection.ensure_connection()
        except Exception as exc:  # pragma: no cover - infrastructure failure
            return Response(
                {"status": "error", "detail": str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"status": "ok"})


class WeeklyOffRuleViewSet(viewsets.ModelViewSet):
    queryset = WeeklyOffRule.objects.all()
    serializer_class = WeeklyOffRuleSerializer


class PublicHolidayViewSet(viewsets.ModelViewSet):
    queryset = PublicHoliday.objects.prefetch_related("brands").all()
    serializer_class = PublicHolidaySerializer


class LeaveViewSet(viewsets.ModelViewSet):
    queryset = Leave.objects.select_related("employee").all()
    serializer_class = LeaveSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params
        if params.get("employee"):
            queryset = queryset.filter(employee_id=params["employee"])
        if params.get("status"):
            queryset = queryset.filter(status=params["status"].upper())
        return queryset

    @action(detail=True, methods=["post"], url_path="impact-analysis")
    def impact_analysis(self, request, pk=None):
        """POST /api/leaves/:id/impact-analysis/ -> n8n leave assistant."""
        leave = self.get_object()
        leave_type = request.data.get("type") or leave.type
        result = analyze_leave_impact(
            leave,
            reason=str(request.data.get("reason", "")),
            leave_type=leave_type,
        )
        return Response(
            {
                "request_id": leave.id,
                "employee": {"id": leave.employee_id, "name": leave.employee.name},
                "leave": {
                    "start_date": leave.start_date.isoformat(),
                    "end_date": leave.end_date.isoformat(),
                    "type": leave_type,
                },
                **result,
            }
        )


class CompOffViewSet(viewsets.ModelViewSet):
    queryset = CompOff.objects.select_related("employee").all()
    serializer_class = CompOffSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.query_params.get("employee"):
            queryset = queryset.filter(
                employee_id=self.request.query_params["employee"]
            )
        return queryset


class EmployeeDayStatusViewSet(viewsets.ModelViewSet):
    queryset = EmployeeDayStatus.objects.select_related("employee").all()
    serializer_class = EmployeeDayStatusSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.query_params.get("employee"):
            queryset = queryset.filter(
                employee_id=self.request.query_params["employee"]
            )
        return queryset


def _roster_queryset():
    return Roster.objects.annotate(
        entry_count=Count("entries", distinct=True),
        open_conflicts=Count(
            "conflicts", filter=Q(conflicts__resolved=False), distinct=True
        ),
    )


class RosterGenerateView(APIView):
    """POST /api/rosters/generate/ with {year, month}."""

    def post(self, request):
        try:
            year = int(request.data.get("year"))
            month = int(request.data.get("month"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "year and month are required integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not 1 <= month <= 12:
            return Response(
                {"detail": "month must be between 1 and 12."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        discard = str(request.data.get("discard_overrides", "")).lower() in (
            "1",
            "true",
            "yes",
        )
        roster = generate_roster(year, month, discard_overrides=discard)
        notify_roster_generated(roster)
        roster = _roster_queryset().get(pk=roster.pk)
        return Response(RosterSerializer(roster).data, status=status.HTTP_201_CREATED)


class RosterViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = _roster_queryset()
    serializer_class = RosterSerializer

    # --- entries ---------------------------------------------------------
    @action(detail=True, methods=["get"])
    def entries(self, request, pk=None):
        """GET /api/rosters/:id/entries/?view=company|pod|brand|process|employee&id="""
        roster = self.get_object()
        entries = roster.entries.select_related(
            "employee", "brand", "process", "shift"
        )
        view = request.query_params.get("view", "company")
        view_id = request.query_params.get("id")
        if view == "pod" and view_id:
            entries = entries.filter(employee__pod_id=view_id)
        elif view == "brand" and view_id:
            entries = entries.filter(brand_id=view_id)
        elif view == "process" and view_id:
            entries = entries.filter(process_id=view_id)
        elif view == "employee" and view_id:
            entries = entries.filter(employee_id=view_id)
        elif view not in ("company", "pod", "brand", "process", "employee"):
            return Response(
                {"detail": "unknown view; use company, pod, brand, process or employee."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        entries = entries.order_by("date", "employee__name")
        return Response(RosterEntrySerializer(entries, many=True).data)

    @action(
        detail=True,
        methods=["patch"],
        url_path=r"entries/(?P<entry_id>[^/.]+)",
    )
    def update_entry(self, request, pk=None, entry_id=None):
        """PATCH a single entry and revalidate only the affected date(s)."""
        roster = self.get_object()
        try:
            entry = roster.entries.select_related("employee", "process").get(pk=entry_id)
        except RosterEntry.DoesNotExist:
            return Response(
                {"detail": "Entry not found."}, status=status.HTTP_404_NOT_FOUND
            )

        serializer = RosterEntrySerializer(entry, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        force = str(request.data.get("force", "")).lower() in ("1", "true", "yes")

        old_date = entry.date
        new_status = data.get("status", entry.status)
        new_process = data.get("process", entry.process)
        new_brand = data.get("brand", entry.brand)
        new_employee = data.get("employee", entry.employee)
        new_date = data.get("date", entry.date)

        if new_status == RosterEntry.WORKING:
            if new_process is None:
                return Response(
                    {"detail": "A working entry requires a process."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            context = EligibilityContext(
                min(old_date, new_date), max(old_date, new_date)
            )
            week_start = new_date - timedelta(days=new_date.weekday())
            weekly = roster.entries.filter(
                employee=new_employee,
                status=RosterEntry.WORKING,
                date__range=(week_start, week_start + timedelta(days=6)),
            ).exclude(pk=entry.pk).count()
            check = context.check(
                new_employee,
                new_date,
                new_process.brand,
                new_process,
                weekly_workdays=weekly,
            )
            if not check.eligible and not force:
                return Response(
                    {
                        "detail": "Employee is not eligible for this slot.",
                        "reasons": list(check.reasons),
                        "message": check.message,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Replacing an off day: drop the non-working row for this employee.
            roster.entries.filter(
                employee=new_employee,
                date=new_date,
                status__in=[
                    RosterEntry.WEEKLY_OFF,
                    RosterEntry.LEAVE,
                    RosterEntry.COMP_OFF,
                    RosterEntry.HOLIDAY,
                ],
            ).exclude(pk=entry.pk).delete()
            data.setdefault("brand", new_process.brand)
            serializer.save(is_manual_override=True)
        else:
            serializer.save(is_manual_override=True)

        entry.refresh_from_db()
        validate_roster(roster, dates={old_date, entry.date})
        conflicts = roster.conflicts.filter(date__in={old_date, entry.date})
        return Response(
            {
                "entry": RosterEntrySerializer(entry).data,
                "conflicts": ConflictSerializer(conflicts, many=True).data,
            }
        )

    # --- validation / conflicts ------------------------------------------
    @action(detail=True, methods=["post"])
    def validate(self, request, pk=None):
        roster = self.get_object()
        conflicts = validate_roster(roster)
        return Response(
            {
                "conflicts": ConflictSerializer(
                    sorted(conflicts, key=lambda c: (c.date, c.severity, c.code)),
                    many=True,
                ).data,
                "open_mandatory": roster.conflicts.filter(
                    severity=Conflict.MANDATORY, resolved=False
                ).count(),
            }
        )

    @action(detail=True, methods=["get"])
    def conflicts(self, request, pk=None):
        roster = self.get_object()
        conflicts = roster.conflicts.select_related("brand", "process", "employee")
        severity = request.query_params.get("severity")
        if severity:
            conflicts = conflicts.filter(severity=severity.upper())
        resolved = request.query_params.get("resolved")
        if resolved is not None:
            conflicts = conflicts.filter(resolved=resolved.lower() in ("1", "true", "yes"))
        return Response(ConflictSerializer(conflicts, many=True).data)

    @action(
        detail=True,
        methods=["post"],
        url_path=r"conflicts/(?P<conflict_id>[^/.]+)/explain",
    )
    def explain(self, request, pk=None, conflict_id=None):
        roster = self.get_object()
        try:
            conflict = roster.conflicts.select_related(
                "brand", "process", "employee"
            ).get(pk=conflict_id)
        except Conflict.DoesNotExist:
            return Response(
                {"detail": "Conflict not found."}, status=status.HTTP_404_NOT_FOUND
            )
        result = explain_conflict(conflict)
        payload = {"conflict": ConflictSerializer(conflict).data, **result}
        return Response(payload)

    @action(detail=True, methods=["post"], url_path="monthly-report")
    def monthly_report(self, request, pk=None):
        """POST /api/rosters/:id/monthly-report/ -> n8n operations report."""
        roster = self.get_object()
        result = analyze_month(roster)
        return Response(
            {
                "report_id": roster.id,
                "month": roster.month,
                "year": roster.year,
                **result,
            }
        )

    @action(detail=True, methods=["post"], url_path="conflict-explainer")
    def conflict_explainer(self, request, pk=None):
        """POST /api/rosters/:id/conflict-explainer/ -> Roster AI Conflict Explainer."""
        roster = self.get_object()
        result = explain_roster_conflicts(roster)
        return Response(
            {
                "roster_id": roster.id,
                "month": roster.month,
                "year": roster.year,
                **result,
            }
        )

    # --- publish / export / summary --------------------------------------
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        roster = self.get_object()
        blocking = roster.conflicts.filter(
            severity=Conflict.MANDATORY, resolved=False
        )
        if blocking.exists():
            return Response(
                {
                    "detail": "Resolve mandatory conflicts before publishing.",
                    "open_mandatory": blocking.count(),
                    "conflicts": ConflictSerializer(blocking, many=True).data,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        roster.status = Roster.PUBLISHED
        roster.save(update_fields=["status"])
        return Response(RosterSerializer(_roster_queryset().get(pk=roster.pk)).data)

    @action(detail=True, methods=["get"])
    def export(self, request, pk=None):
        roster = self.get_object()
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = (
            f'attachment; filename="roster-{roster.year}-{roster.month:02d}.csv"'
        )
        writer = csv.writer(response)
        writer.writerow(
            ["date", "employee", "brand", "process", "shift", "status", "note"]
        )
        entries = roster.entries.select_related(
            "employee", "brand", "process", "shift"
        ).order_by("date", "employee__name")
        for entry in entries:
            writer.writerow(
                [
                    entry.date.isoformat(),
                    entry.employee.name,
                    entry.brand.name if entry.brand else "",
                    entry.process.name if entry.process else "",
                    entry.shift.name if entry.shift else "",
                    entry.status,
                    entry.note,
                ]
            )
        return response

    @action(detail=True, methods=["post"])
    def summary(self, request, pk=None):
        roster = self.get_object()
        event = send_summary(roster)
        return Response({"status": event.status, "event": event.id})

    # --- post-generation change flow -------------------------------------
    @action(detail=True, methods=["get"])
    def suggestions(self, request, pk=None):
        roster = self.get_object()
        date_param = request.query_params.get("date")
        process_id = request.query_params.get("process")
        if not date_param or not process_id:
            return Response(
                {"detail": "date and process query parameters are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from datetime import date as date_cls

        from brands.models import Process

        try:
            day = date_cls.fromisoformat(date_param)
            process = Process.objects.select_related("brand").get(pk=process_id)
        except (ValueError, Process.DoesNotExist):
            return Response(
                {"detail": "Invalid date or process."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(suggest_resolutions(roster, day, process))

    @action(detail=True, methods=["post"], url_path="apply-resolution")
    def apply_resolution_view(self, request, pk=None):
        roster = self.get_object()
        from datetime import date as date_cls

        from brands.models import Process
        from employees.models import Employee

        try:
            day = date_cls.fromisoformat(str(request.data.get("date")))
            process = Process.objects.select_related("brand").get(
                pk=request.data.get("process")
            )
            employee = Employee.objects.get(pk=request.data.get("employee"))
        except (ValueError, TypeError, Process.DoesNotExist, Employee.DoesNotExist):
            return Response(
                {"detail": "date, process and employee are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        force = str(request.data.get("force", "")).lower() in ("1", "true", "yes")
        try:
            entry, conflicts = apply_resolution(
                roster,
                day,
                process,
                employee,
                note=request.data.get("note", ""),
                force=force,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {
                "entry": RosterEntrySerializer(entry).data,
                "conflicts": ConflictSerializer(conflicts, many=True).data,
            }
        )
