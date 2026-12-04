"""Deterministic roster generation (plan §8.3).

The engine never asks an LLM or workflow tool for decisions: demand comes from
CoverageRule rows, candidates come from eligibility, and ties break on stable
keys so a rerun of the same data produces the same roster.
"""
from collections import defaultdict

from django.db import transaction
from django.utils import timezone

from brands.models import Shift
from scheduling.models import Roster, RosterEntry

from .calendar import iso_week_key, month_bounds, month_dates
from .eligibility import EligibilityContext
from .validator import validate_roster


def generate_roster(year, month, *, discard_overrides=False):
    """Generate (or regenerate) the roster for a month.

    Manual overrides are preserved unless ``discard_overrides`` is set. A
    regeneration bumps the roster version and reruns full validation.
    """
    start, end = month_bounds(year, month)
    with transaction.atomic():
        roster, created = Roster.objects.get_or_create(year=year, month=month)
        roster.version = 1 if created else roster.version + 1
        roster.status = Roster.DRAFT
        roster.generated_at = None
        roster.save()

        if discard_overrides:
            roster.entries.all().delete()
        else:
            roster.entries.filter(is_manual_override=False).delete()
        preserved = list(
            roster.entries.select_related("employee", "brand", "process", "shift")
        )

        ctx = EligibilityContext(start, end)
        shifts = _shifts_by_process()

        # State seeded from preserved manual entries.
        workdays = {}
        assigned = defaultdict(set)  # (date, process_id) -> {employee_id}
        weekly_counts = defaultdict(int)  # (employee_id, week) -> working days
        brand_weeks = set()  # (employee_id, brand_id, week)
        for entry in preserved:
            workdays[(entry.employee_id, entry.date)] = entry
            if entry.status == RosterEntry.WORKING:
                week = iso_week_key(entry.date)
                weekly_counts[(entry.employee_id, week)] += 1
                brand_weeks.add((entry.employee_id, entry.brand_id, week))
                if entry.process_id:
                    assigned[(entry.date, entry.process_id)].add(entry.employee_id)

        new_entries = []
        status_entries = {}

        # 1. Non-working day statuses for every active employee.
        for day in month_dates(year, month):
            for employee in ctx.active_employees:
                if (employee.id, day) in workdays:
                    continue
                status, assignment = ctx.day_status(employee, day)
                if not status:
                    continue
                note = ""
                if status == RosterEntry.HOLIDAY:
                    note = ctx.holiday_name(
                        day, assignment.brand_id if assignment else None
                    )
                entry = RosterEntry(
                    roster=roster,
                    employee=employee,
                    date=day,
                    status=status,
                    note=note,
                )
                new_entries.append(entry)
                status_entries[(employee.id, day)] = entry

        # 2. Demand table: (pool size, required staff, date, process), ordered so
        #    the tightest and largest requirements are filled first.
        demand = []
        for day in month_dates(year, month):
            for process in ctx.processes.values():
                required = ctx.required_staff(process, day)
                if required <= 0:
                    continue
                pool = sum(
                    1
                    for employee in ctx.active_employees
                    if ctx.matching_assignment(
                        employee, day, process.brand_id, process.id
                    )
                )
                demand.append((pool, required, day, process))
        demand.sort(key=lambda item: (item[0], -item[1], item[2], item[3].id))

        def assign(employee, day, process, brand, shift):
            # A deferred weekly off replaces the queued non-working row.
            stale = status_entries.pop((employee.id, day), None)
            if stale is not None:
                new_entries.remove(stale)
            entry = RosterEntry(
                roster=roster,
                employee=employee,
                date=day,
                brand=brand,
                process=process,
                shift=shift,
                status=RosterEntry.WORKING,
            )
            new_entries.append(entry)
            workdays[(employee.id, day)] = entry
            assigned[(day, process.id)].add(employee.id)
            week = iso_week_key(day)
            weekly_counts[(employee.id, week)] += 1
            brand_weeks.add((employee.id, brand.id, week))

        for _pool, required, day, process in demand:
            brand = process.brand
            filled = assigned[(day, process.id)]
            gap = required - len(filled)
            if gap <= 0:
                continue

            busy = {employee_id for (employee_id, work_day) in workdays if work_day == day}
            week = iso_week_key(day)
            ranked = []
            for employee in ctx.active_employees:
                if employee.id in filled:
                    continue
                weekly = weekly_counts[(employee.id, week)]
                result = ctx.check(
                    employee,
                    day,
                    brand,
                    process,
                    weekly_workdays=weekly,
                    busy_employee_ids=busy,
                )
                if not result.eligible:
                    continue
                score = (
                    0 if result.assignment and result.assignment.is_primary else 1,
                    weekly,
                    0 if (employee.id, brand.id, week) in brand_weeks else 1,
                    -len(ctx.assignments_by_employee.get(employee.id, ())),
                    employee.name.lower(),
                    employee.id,
                )
                ranked.append((score, employee))
            ranked.sort(key=lambda pair: pair[0])

            for _score, employee in ranked[:gap]:
                assign(employee, day, process, brand, shifts.get(process.id))
                filled.add(employee.id)

            # 4. Repair pass: defer a weekly off when coverage would otherwise
            #    be lost. Validation records the PREFERENCE conflict.
            gap = required - len(filled)
            if gap <= 0:
                continue
            swaps = []
            for employee in ctx.active_employees:
                if employee.id in filled or employee.id in busy:
                    continue
                weekly = weekly_counts[(employee.id, week)]
                if weekly >= employee.max_working_days_per_week:
                    continue
                normal = ctx.check(
                    employee,
                    day,
                    brand,
                    process,
                    weekly_workdays=weekly,
                    busy_employee_ids=busy,
                )
                if normal.eligible or normal.reasons != ("weekly_off",):
                    continue
                swap = ctx.check(
                    employee,
                    day,
                    brand,
                    process,
                    weekly_workdays=weekly,
                    busy_employee_ids=busy,
                    ignore_weekly_off=True,
                )
                if not swap.eligible:
                    continue
                swaps.append((weekly, employee.name.lower(), employee.id, employee, swap))
            swaps.sort(key=lambda item: item[:3])
            for _weekly, _name, _id, employee, swap in swaps[:gap]:
                assign(employee, day, process, brand, shifts.get(process.id))
                filled.add(employee.id)

        RosterEntry.objects.bulk_create(new_entries)

        validate_roster(roster)

        roster.status = Roster.GENERATED
        roster.generated_at = timezone.now()
        roster.save(update_fields=["status", "generated_at"])
    return roster


def _shifts_by_process():
    shifts = {}
    for shift in Shift.objects.order_by("process_id", "start_time", "id"):
        shifts.setdefault(shift.process_id, shift)
    return shifts
