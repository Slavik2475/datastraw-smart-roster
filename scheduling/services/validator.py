"""Roster validation (plan §8.4).

Validation is reusable: a full pass runs after generation, and a scoped pass
(dates only) runs after a manual edit so only the affected cells are
recomputed. Eligibility for a single slot lives in ``eligibility.py`` and is
kept separate from these consistency checks.
"""
from collections import defaultdict

from scheduling.models import Conflict, RosterEntry

from .calendar import iso_week_key, month_bounds, month_dates
from .eligibility import EligibilityContext

SEVERITY_BY_CODE = {
    Conflict.COVERAGE_GAP: Conflict.MANDATORY,
    Conflict.INSUFFICIENT_STAFF: Conflict.MANDATORY,
    Conflict.DOUBLE_BOOKED: Conflict.MANDATORY,
    Conflict.LEAVE_CONFLICT: Conflict.MANDATORY,
    Conflict.WEEKLY_OFF_BLOCKED: Conflict.PREFERENCE,
    Conflict.OVERLOADED: Conflict.WARNING,
    Conflict.ASSIGNMENT_EXPIRED: Conflict.MANDATORY,
    Conflict.HOLIDAY_CONFLICT: Conflict.MANDATORY,
}


def validate_roster(roster, *, dates=None, entries=None):
    """Validate the roster, replacing conflicts for the affected dates.

    ``dates=None`` validates the whole month and replaces every conflict.
    Passing dates performs an incremental pass for those dates only.
    ``entries`` lets callers validate an explicit set of entries (used for
    per-edit checks and consistency tests).
    """
    start, end = month_bounds(roster.year, roster.month)
    ctx = EligibilityContext(start, end)
    if entries is None:
        all_entries = list(
            roster.entries.select_related("employee", "brand", "process").all()
        )
    else:
        all_entries = list(entries)

    if dates is None:
        scope = set(month_dates(roster.year, roster.month))
        roster.conflicts.all().delete()
    else:
        scope = {day for day in dates}
        roster.conflicts.filter(date__in=scope).delete()

    conflicts = []

    def add(day, code, message, *, brand=None, process=None, employee=None):
        conflicts.append(
            Conflict(
                roster=roster,
                date=day,
                brand=brand,
                process=process,
                employee=employee,
                severity=SEVERITY_BY_CODE[code],
                code=code,
                message=message,
            )
        )

    scoped = [entry for entry in all_entries if entry.date in scope]

    # --- employee-day checks ---------------------------------------------
    seen = defaultdict(list)
    weekly_counts = defaultdict(int)
    for entry in all_entries:
        if entry.status == RosterEntry.WORKING:
            weekly_counts[(entry.employee_id, iso_week_key(entry.date))] += 1

    for entry in scoped:
        if entry.status != RosterEntry.WORKING:
            continue
        employee = entry.employee
        day = entry.date
        brand_id = entry.brand_id

        seen[(employee.id, day)].append(entry)

        if (employee.id, day) in ctx.leave_by_employee_date:
            add(
                day,
                Conflict.LEAVE_CONFLICT,
                f"{employee.name} is on approved leave on {day}.",
                brand=entry.brand,
                process=entry.process,
                employee=employee,
            )
        if (employee.id, day) in ctx.comp_off_by_employee_date:
            add(
                day,
                Conflict.LEAVE_CONFLICT,
                f"{employee.name} has an approved compensatory off on {day}.",
                brand=entry.brand,
                process=entry.process,
                employee=employee,
            )
        if (employee.id, day) in ctx.day_status_by_employee_date:
            add(
                day,
                Conflict.LEAVE_CONFLICT,
                f"{employee.name} is marked unavailable on {day}.",
                brand=entry.brand,
                process=entry.process,
                employee=employee,
            )
        if ctx.is_weekly_off(employee, day, brand_id):
            add(
                day,
                Conflict.WEEKLY_OFF_BLOCKED,
                f"{employee.name} is scheduled to work on their weekly off "
                f"({day}). Weekly off deferred.",
                brand=entry.brand,
                process=entry.process,
                employee=employee,
            )
        if entry.process_id and not ctx.operates(entry.process, day):
            holiday = ctx.is_holiday(day, brand_id)
            reason = (
                f"public holiday ({ctx.holiday_name(day, brand_id)})"
                if holiday
                else "the operating calendar is closed"
            )
            add(
                day,
                Conflict.HOLIDAY_CONFLICT,
                f"{entry.process.name} is not operating on {day}: {reason}.",
                brand=entry.brand,
                process=entry.process,
                employee=employee,
            )
        if entry.brand_id and entry.process_id:
            assignment = ctx.matching_assignment(
                employee, day, entry.brand_id, entry.process_id
            )
            if assignment is None:
                add(
                    day,
                    Conflict.ASSIGNMENT_EXPIRED,
                    f"{employee.name} has no assignment valid on {day} for "
                    f"{entry.brand.name} / {entry.process.name}.",
                    brand=entry.brand,
                    process=entry.process,
                    employee=employee,
                )

        week = iso_week_key(day)
        if weekly_counts[(employee.id, week)] > employee.max_working_days_per_week:
            add(
                day,
                Conflict.OVERLOADED,
                f"{employee.name} is scheduled {weekly_counts[(employee.id, week)]} "
                f"days in ISO week {week[1]}, above the limit of "
                f"{employee.max_working_days_per_week}.",
                brand=entry.brand,
                process=entry.process,
                employee=employee,
            )

    for (employee_id, day), entries in seen.items():
        if len(entries) > 1:
            add(
                day,
                Conflict.DOUBLE_BOOKED,
                f"{entries[0].employee.name} is booked on {len(entries)} "
                f"processes on {day}.",
                brand=entries[0].brand,
                process=entries[0].process,
                employee=entries[0].employee,
            )

    # --- coverage checks --------------------------------------------------
    staffed = defaultdict(set)
    for entry in all_entries:
        if entry.status == RosterEntry.WORKING and entry.process_id:
            staffed[(entry.date, entry.process_id)].add(entry.employee_id)

    for day in sorted(scope):
        for process in ctx.processes.values():
            required = ctx.required_staff(process, day)
            if required <= 0:
                continue
            count = len(staffed[(day, process.id)])
            if count >= required:
                continue
            code = Conflict.COVERAGE_GAP if count == 0 else Conflict.INSUFFICIENT_STAFF
            add(
                day,
                code,
                f"{process.brand.name} / {process.name} needs {required} staff on "
                f"{day} but has {count}.",
                brand=process.brand,
                process=process,
            )

    Conflict.objects.bulk_create(conflicts)
    return conflicts


def open_mandatory_conflicts(roster):
    return roster.conflicts.filter(
        severity=Conflict.MANDATORY, resolved=False
    )

