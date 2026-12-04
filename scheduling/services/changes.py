"""Post-generation change handling (plan §3.6 / §8.5).

When an employee becomes unavailable after generation, the affected working
entries are removed, coverage is revalidated into gaps, and candidate
resolutions are surfaced. Applying a resolution writes a manual override and
revalidates only the affected date.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Count

from brands.models import Process
from scheduling.models import Conflict, EmployeeDayStatus, Roster, RosterEntry

from .calendar import month_bounds
from .eligibility import EligibilityContext
from .validator import validate_roster


def roster_for_date(day):
    return Roster.objects.filter(year=day.year, month=day.month).first()


@transaction.atomic
def mark_unavailable(employee, start_date, end_date, *, status="UNAVAILABLE", note=""):
    """Record unavailability and flag every affected coverage gap.

    Returns a summary dict with the created day statuses, removed entries and
    the gaps produced by revalidation.
    """
    if end_date < start_date:
        raise ValueError("end_date must not be before start_date.")

    statuses = []
    day = start_date
    while day <= end_date:
        day_status, _created = EmployeeDayStatus.objects.update_or_create(
            employee=employee,
            date=day,
            defaults={"status": status, "note": note},
        )
        statuses.append(day_status)
        day += timedelta(days=1)

    affected = []
    removed = []
    rosters = {}
    day = start_date
    while day <= end_date:
        roster = roster_for_date(day)
        if roster is not None:
            rosters[roster.id] = roster
            entries = roster.entries.filter(
                employee=employee,
                date=day,
                status=RosterEntry.WORKING,
            )
            for entry in entries:
                removed.append(
                    {
                        "id": entry.id,
                        "date": entry.date.isoformat(),
                        "brand": entry.brand_id,
                        "process": entry.process_id,
                    }
                )
            entries.delete()
            affected.append((roster.id, day))
        day += timedelta(days=1)

    gaps = []
    for roster_id, roster in rosters.items():
        dates = [day for rid, day in affected if rid == roster_id]
        validate_roster(roster, dates=dates)
        for conflict in roster.conflicts.filter(
            date__in=dates, code__in=[Conflict.COVERAGE_GAP, Conflict.INSUFFICIENT_STAFF]
        ).select_related("brand", "process"):
            gaps.append(
                {
                    "conflict_id": conflict.id,
                    "date": conflict.date.isoformat(),
                    "brand": conflict.brand_id,
                    "process": conflict.process_id,
                    "code": conflict.code,
                    "severity": conflict.severity,
                    "message": conflict.message,
                }
            )

    return {
        "employee": employee.id,
        "statuses": [day_status.id for day_status in statuses],
        "removed_entries": removed,
        "gaps": gaps,
    }


def suggest_resolutions(roster, day, process):
    """Rank candidate employees who could fill a process on a date.

    Categories: ``weekly_off_swap`` (only blocked by a weekly off),
    ``unused_capacity`` (assigned to this process, not yet working that date)
    and ``cross_trained`` (assigned to another process on the same brand).
    """
    start, end = month_bounds(roster.year, roster.month)
    ctx = EligibilityContext(start, end)

    working = set(
        roster.entries.filter(date=day, status=RosterEntry.WORKING).values_list(
            "employee_id", flat=True
        )
    )
    week_start, week_end = _week_range(day)
    weekly_by_employee = {
        row["employee_id"]: row["total"]
        for row in roster.entries.filter(
            status=RosterEntry.WORKING,
            date__range=(week_start, week_end),
        )
        .values("employee_id")
        .annotate(total=Count("id"))
    }

    def weekly_days(employee_id):
        return weekly_by_employee.get(employee_id, 0)

    suggestions = []
    for employee in ctx.active_employees:
        if employee.id in working:
            continue
        check = ctx.check(employee, day, process.brand, process)
        if check.eligible:
            assignment = check.assignment
            if assignment and assignment.process_id == process.id:
                kind = "unused_capacity"
            else:
                kind = "cross_trained"
            suggestions.append(
                {
                    "employee": employee.id,
                    "employee_name": employee.name,
                    "kind": kind,
                    "requires_weekly_off_swap": False,
                    "weekly_working_days": weekly_days(employee.id),
                }
            )
            continue
        relaxed = ctx.check(
            employee, day, process.brand, process, ignore_weekly_off=True
        )
        if relaxed.eligible and check.reasons == ("weekly_off",):
            suggestions.append(
                {
                    "employee": employee.id,
                    "employee_name": employee.name,
                    "kind": "weekly_off_swap",
                    "requires_weekly_off_swap": True,
                    "weekly_working_days": weekly_days(employee.id),
                }
            )

    suggestions.sort(
        key=lambda item: (
            item["requires_weekly_off_swap"],
            item["weekly_working_days"],
            item["employee_name"].lower(),
            item["employee"],
        )
    )
    return suggestions


@transaction.atomic
def apply_resolution(roster, day, process, employee, *, note="", force=False):
    """Assign an employee to a gap, then revalidate just that date."""
    start, end = month_bounds(roster.year, roster.month)
    ctx = EligibilityContext(start, end)
    check = ctx.check(employee, day, process.brand, process)
    if not check.eligible and not force:
        raise ValueError(check.message or "Employee is not eligible for this slot.")

    # Remove a non-working row so the resolution can take its place.
    roster.entries.filter(employee=employee, date=day, status__in=[
        RosterEntry.WEEKLY_OFF,
        RosterEntry.LEAVE,
        RosterEntry.COMP_OFF,
        RosterEntry.HOLIDAY,
    ]).delete()

    entry, _created = RosterEntry.objects.update_or_create(
        roster=roster,
        employee=employee,
        date=day,
        defaults={
            "brand": process.brand,
            "process": process,
            "status": RosterEntry.WORKING,
            "is_manual_override": True,
            "note": note or "Resolution applied by manager",
        },
    )
    validate_roster(roster, dates=[day])
    conflicts = roster.conflicts.filter(date=day)
    return entry, conflicts


def _week_range(day):
    start = day - timedelta(days=day.weekday())
    return (start, start + timedelta(days=6))
