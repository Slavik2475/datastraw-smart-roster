"""Builders for the JSON contracts posted to the n8n AI workflows.

Each function is pure: it reads the database and returns the payload, so the
webhook client in ``automation.services`` stays a thin transport layer.
"""
from collections import defaultdict
from datetime import timedelta

from django.db.models import Count

from scheduling.models import Roster, RosterEntry
from scheduling.services.calendar import month_bounds
from scheduling.services.eligibility import EligibilityContext


def _days(start, end):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def roster_analysis_payload(roster):
    """Input contract for the ``roster-ai-analysis`` workflow."""
    conflicts = []
    for conflict in (
        roster.conflicts.filter(resolved=False)
        .select_related("employee", "process")
        .order_by("date", "severity", "code")
    ):
        item = {"type": conflict.code}
        if conflict.employee_id:
            item["employee"] = conflict.employee.name
        if conflict.process_id:
            item["process"] = conflict.process.name
        item["date"] = conflict.date.isoformat()
        item["description"] = conflict.message
        conflicts.append(item)
    return {
        "roster_id": roster.id,
        "month": roster.month,
        "year": roster.year,
        "conflicts": conflicts,
    }


def leave_impact_payload(leave, *, reason="", leave_type=None):
    """Input contract for the ``roster-ai-leave-analysis`` workflow."""
    employee = leave.employee
    start, end = leave.start_date, leave.end_date
    ctx = EligibilityContext(start, end)
    assignments = ctx.assignments_by_employee.get(employee.id, [])

    affected = []
    slots = []
    seen = set()
    for day in _days(start, end):
        roster = Roster.objects.filter(year=day.year, month=day.month).first()
        assigned_by_process = {}
        shift_name = ""
        if roster is not None:
            assigned_by_process = {
                row["process_id"]: row["total"]
                for row in roster.entries.filter(
                    status=RosterEntry.WORKING, date=day
                )
                .values("process_id")
                .annotate(total=Count("id"))
            }
            entry = (
                roster.entries.filter(
                    employee=employee, date=day, status=RosterEntry.WORKING
                )
                .select_related("shift")
                .first()
            )
            if entry is not None and entry.shift_id:
                shift_name = entry.shift.name

        for assignment in assignments:
            if not assignment.is_valid_on(day):
                continue
            processes = (
                [assignment.process]
                if assignment.process_id
                else list(assignment.brand.processes.all())
            )
            for process in processes:
                key = (process.id, day)
                if key in seen or not ctx.operates(process, day):
                    continue
                seen.add(key)
                affected.append(
                    {
                        "brand": assignment.brand.name,
                        "process": process.name,
                        "date": day.isoformat(),
                        "shift": shift_name,
                        "required_staff": ctx.required_staff(process, day),
                        "currently_assigned": assigned_by_process.get(process.id, 0),
                    }
                )
                slots.append((day, process))

    # Employees already working any process on a date cannot cover it.
    working_by_date = defaultdict(set)
    for row in RosterEntry.objects.filter(
        status=RosterEntry.WORKING,
        date__gte=start,
        date__lte=end,
    ).values("employee_id", "date"):
        working_by_date[row["date"]].add(row["employee_id"])

    candidates = {}
    for day, process in slots:
        busy = working_by_date.get(day, set())
        for candidate in ctx.active_employees:
            if candidate.id == employee.id:
                continue
            check = ctx.check(
                candidate,
                day,
                process.brand,
                process,
                busy_employee_ids=busy & {candidate.id},
            )
            if not check.eligible:
                continue
            record = candidates.setdefault(
                candidate.id,
                {
                    "id": candidate.id,
                    "name": candidate.name,
                    "eligible_processes": set(),
                    "available_dates": set(),
                },
            )
            record["eligible_processes"].add(process.name)
            record["available_dates"].add(day.isoformat())

    backup_candidates = [
        {
            "id": record["id"],
            "name": record["name"],
            "eligible_processes": sorted(record["eligible_processes"]),
            "available_dates": sorted(record["available_dates"]),
        }
        for record in candidates.values()
    ]
    backup_candidates.sort(
        key=lambda item: (-len(item["available_dates"]), item["name"].lower())
    )

    return {
        "request_id": leave.id,
        "employee": {"id": employee.id, "name": employee.name},
        "leave": {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "type": (leave_type or leave.type),
            "reason": reason or "",
        },
        "affected_assignments": affected,
        "backup_candidates": backup_candidates,
    }


def monthly_report_payload(roster):
    """Input contract for the ``roster-ai-monthly-report`` workflow."""
    start, end = month_bounds(roster.year, roster.month)
    ctx = EligibilityContext(start, end)

    working_entries = roster.entries.filter(status=RosterEntry.WORKING)
    assigned_by_slot = {
        (row["process_id"], row["date"]): row["total"]
        for row in working_entries.values("process_id", "date").annotate(
            total=Count("id")
        )
    }
    workload = [
        {"employee": row["employee__name"], "assignments": row["total"]}
        for row in working_entries.values("employee__name")
        .annotate(total=Count("id"))
        .order_by("employee__name")
    ]

    brand_stats = {}
    process_unfilled = defaultdict(int)
    unfilled_total = 0

    for day in _days(start, end):
        for process in ctx.processes.values():
            required = ctx.required_staff(process, day)
            if required <= 0:
                continue
            assigned = assigned_by_slot.get((process.id, day), 0)
            shortfall = max(required - assigned, 0)
            unfilled_total += shortfall
            process_unfilled[process.name] += shortfall

            brand = process.brand
            stats = brand_stats.setdefault(
                brand.id,
                {"brand": brand.name, "required": 0, "assigned": 0, "unfilled": 0},
            )
            stats["required"] += required
            stats["assigned"] += assigned
            stats["unfilled"] += shortfall

    assigned_total = sum(item["assignments"] for item in workload)
    total_assignments = assigned_total + unfilled_total
    coverage_rate = (
        round(assigned_total / total_assignments * 100, 3) if total_assignments else 0.0
    )

    brand_performance = sorted(
        brand_stats.values(),
        key=lambda item: (-item["unfilled"], item["brand"].lower()),
    )
    process_performance = sorted(
        (
            {"process": name, "unfilled": unfilled}
            for name, unfilled in process_unfilled.items()
            if unfilled
        ),
        key=lambda item: (-item["unfilled"], item["process"].lower()),
    )

    recurring_issues = [
        f"{item['brand']} has {item['unfilled']} unfilled shifts"
        for item in brand_performance
        if item["unfilled"]
    ][:3]
    recurring_issues += [
        f"{item['process']} has {item['unfilled']} unfilled shifts"
        for item in process_performance[:2]
    ]
    if workload:
        counts = [item["assignments"] for item in workload]
        recurring_issues.append(
            f"Workload ranges from {min(counts)} to {max(counts)} assignments per employee"
        )

    return {
        "report_id": roster.id,
        "month": roster.month,
        "year": roster.year,
        "total_employees": len(ctx.active_employees),
        "total_assignments": total_assignments,
        "completed_assignments": assigned_total,
        "unfilled_assignments": unfilled_total,
        "coverage_rate": coverage_rate,
        "employee_workload": workload,
        "brand_performance": brand_performance,
        "process_performance": process_performance,
        "recurring_issues": recurring_issues,
    }
