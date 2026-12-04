"""Eligibility rules and the month-scoped data snapshot they run against.

Eligibility is a pure decision about one employee and one date/process slot.
The context object loads everything the engine needs for a date range once, so
allocation and validation do not issue per-slot queries.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db.models import Q

from brands.models import Assignment, CoverageRule, Process
from config.constants import SUNDAY, WEEKDAY_NAMES
from employees.models import Employee
from scheduling.models import (
    CompOff,
    EmployeeDayStatus,
    Leave,
    PublicHoliday,
    WeeklyOffRule,
)

# Machine-readable reasons for an ineligible slot, used by the scheduler and
# surfaced in conflict messages.
REASON_LABELS = {
    "inactive": "employee is inactive",
    "no_assignment": "no valid brand/process assignment for this date",
    "leave": "approved leave",
    "comp_off": "approved compensatory off",
    "unavailable": "marked unavailable/blocked",
    "weekly_off": "weekly off",
    "calendar_closed": "brand/process calendar is closed",
    "overloaded": "weekly working-day limit reached",
    "double_booked": "already working another process on this date",
}


@dataclass(frozen=True)
class EligibilityResult:
    eligible: bool
    reasons: tuple = ()
    assignment: object = None

    def __bool__(self):
        return self.eligible

    @property
    def message(self):
        return "; ".join(REASON_LABELS.get(reason, reason) for reason in self.reasons)


@dataclass
class EmployeeDay:
    """What an employee's day looks like independent of any process."""

    status: str = ""
    holiday: str = ""
    brand_id: int = None
    process_id: int = None


class EligibilityContext:
    """Snapshot of the configuration needed to schedule a date range."""

    def __init__(self, start_date, end_date):
        self.start_date = start_date
        self.end_date = end_date

        self.employees = {
            employee.id: employee
            for employee in Employee.objects.select_related("pod").all()
        }
        self.active_employees = [e for e in self.employees.values() if e.active]

        self.assignments_by_employee = defaultdict(list)
        assignments = (
            Assignment.objects.filter(
                Q(end_date__isnull=True) | Q(end_date__gte=start_date),
                start_date__lte=end_date,
            )
            .select_related("brand", "process")
            .order_by("employee_id", "-is_primary", "start_date", "id")
        )
        for assignment in assignments:
            self.assignments_by_employee[assignment.employee_id].append(assignment)

        self.leave_by_employee_date = {}
        for leave in Leave.objects.filter(
            status=Leave.APPROVED,
            start_date__lte=end_date,
            end_date__gte=start_date,
        ):
            for day in _days_between(leave.start_date, leave.end_date):
                if start_date <= day <= end_date:
                    self.leave_by_employee_date[(leave.employee_id, day)] = leave

        self.comp_off_by_employee_date = {
            (comp.employee_id, comp.date): comp
            for comp in CompOff.objects.filter(
                approved=True, date__gte=start_date, date__lte=end_date
            )
        }

        self.day_status_by_employee_date = {
            (status.employee_id, status.date): status
            for status in EmployeeDayStatus.objects.filter(
                date__gte=start_date, date__lte=end_date
            )
        }

        self.weekly_off_scopes = defaultdict(set)
        for rule in WeeklyOffRule.objects.all():
            self.weekly_off_scopes[(rule.scope_type, rule.scope_id)].add(rule.weekday)

        self.holidays = defaultdict(lambda: {"global": False, "brands": set(), "names": []})
        for holiday in PublicHoliday.objects.filter(
            date__gte=start_date, date__lte=end_date
        ).prefetch_related("brands"):
            record = self.holidays[holiday.date]
            brand_ids = [brand.id for brand in holiday.brands.all()]
            if not brand_ids:
                record["global"] = True
            else:
                record["brands"].update(brand_ids)
            record["names"].append(holiday.name)

        self.coverage_rules_by_process = defaultdict(list)
        for rule in CoverageRule.objects.all():
            self.coverage_rules_by_process[rule.process_id].append(rule)

        self.processes = {
            process.id: process
            for process in Process.objects.select_related("brand", "calendar").all()
        }

    # --- holidays / calendars ---------------------------------------------
    @property
    def holiday_dates(self):
        return set(self.holidays)

    def is_holiday(self, day, brand_id=None):
        record = self.holidays.get(day)
        if not record:
            return False
        if record["global"]:
            return True
        return brand_id is not None and brand_id in record["brands"]

    def holiday_name(self, day, brand_id=None):
        record = self.holidays.get(day)
        if not record:
            return ""
        return ", ".join(record["names"])

    def operates(self, process, day):
        """Whether the process calendar is open on this date."""
        brand = process.brand
        calendar = process.calendar or brand.calendar
        if not calendar.allows_weekday(day.weekday()):
            return False
        holiday = self.is_holiday(day, brand.id)
        if calendar.type == calendar.NO_PUBLIC_HOLIDAYS and holiday:
            return False
        if calendar.type == calendar.NO_SUNDAYS_NO_HOLIDAYS:
            if holiday or day.weekday() == SUNDAY:
                return False
        return True

    # --- weekly offs ------------------------------------------------------
    def resolved_weekly_offs(self, employee, brand_id=None):
        """Most specific weekly-off scope wins: EMPLOYEE > BRAND > POD > GLOBAL."""
        candidates = [
            (WeeklyOffRule.EMPLOYEE, employee.id),
            (WeeklyOffRule.BRAND, brand_id),
            (WeeklyOffRule.POD, employee.pod_id),
            (WeeklyOffRule.GLOBAL, None),
        ]
        for key in candidates:
            if key[1] is None and key[0] != WeeklyOffRule.GLOBAL:
                continue
            if self.weekly_off_scopes.get(key):
                return set(self.weekly_off_scopes[key]), key[0].lower()
        return {SUNDAY}, "default"

    def is_weekly_off(self, employee, day, brand_id=None):
        weekdays, _source = self.resolved_weekly_offs(employee, brand_id)
        return day.weekday() in weekdays

    # --- assignments ------------------------------------------------------
    def matching_assignment(self, employee, day, brand_id, process_id):
        """First assignment valid on the date for this brand/process."""
        for assignment in self.assignments_by_employee.get(employee.id, ()):
            if not assignment.is_valid_on(day):
                continue
            if assignment.brand_id != brand_id:
                continue
            if assignment.process_id is not None and assignment.process_id != process_id:
                continue
            return assignment
        return None

    def has_brand_assignment(self, employee, day, brand_id):
        return any(
            assignment.is_valid_on(day) and assignment.brand_id == brand_id
            for assignment in self.assignments_by_employee.get(employee.id, ())
        )

    def employee_brand_on(self, employee, day):
        """Primary brand the employee works on a date, if any."""
        for assignment in self.assignments_by_employee.get(employee.id, ()):
            if assignment.is_valid_on(day):
                return assignment
        return None

    # --- day status -------------------------------------------------------
    def day_status(self, employee, day):
        """Employee-wide status for a date, ignoring process demand."""
        assignment = self.employee_brand_on(employee, day)
        brand_id = assignment.brand_id if assignment else None

        if (employee.id, day) in self.leave_by_employee_date:
            return "LEAVE", assignment
        if (employee.id, day) in self.comp_off_by_employee_date:
            return "COMP_OFF", assignment
        if self.is_holiday(day, brand_id):
            return "HOLIDAY", assignment
        if self.is_weekly_off(employee, day, brand_id):
            return "WEEKLY_OFF", assignment
        return "", assignment

    # --- coverage ---------------------------------------------------------
    def required_staff(self, process, day):
        """Staffing requirement for a process on a date (0 when closed)."""
        if not self.operates(process, day):
            return 0
        holiday = self.is_holiday(day, process.brand_id)
        matching = [
            rule
            for rule in self.coverage_rules_by_process.get(process.id, ())
            if (rule.weekday is None or rule.weekday == day.weekday())
            and (rule.is_public_holiday is None or rule.is_public_holiday == holiday)
        ]
        if matching:
            best = max(
                matching,
                key=lambda rule: (
                    rule.specificity,
                    rule.weekday is not None,
                    rule.min_staff,
                ),
            )
            return best.min_staff
        return process.default_min_staff

    # --- the ten checks ---------------------------------------------------
    def check(
        self,
        employee,
        day,
        brand,
        process,
        *,
        weekly_workdays=None,
        busy_employee_ids=(),
        ignore_weekly_off=False,
    ):
        """Run the 10-point eligibility check for one employee and one slot."""
        reasons = []

        # 1. active
        if not employee.active:
            reasons.append("inactive")

        # 2/3. assignment valid on date and matching brand/process
        assignment = self.matching_assignment(employee, day, brand.id, process.id)
        if assignment is None:
            reasons.append("no_assignment")

        # 4. approved leave
        if (employee.id, day) in self.leave_by_employee_date:
            reasons.append("leave")

        # 5. approved comp off
        if (employee.id, day) in self.comp_off_by_employee_date:
            reasons.append("comp_off")

        # 6. explicit day override
        if (employee.id, day) in self.day_status_by_employee_date:
            reasons.append("unavailable")

        # 7. weekly off
        if not ignore_weekly_off and self.is_weekly_off(employee, day, brand.id):
            reasons.append("weekly_off")

        # 8. operating calendar / holiday rule
        if not self.operates(process, day):
            reasons.append("calendar_closed")

        # 9. already working that date
        if employee.id in busy_employee_ids:
            reasons.append("double_booked")

        # 10. weekly working-day limit
        if (
            weekly_workdays is not None
            and weekly_workdays >= employee.max_working_days_per_week
        ):
            reasons.append("overloaded")

        return EligibilityResult(
            eligible=not reasons, reasons=tuple(reasons), assignment=assignment
        )


def _days_between(start, end):
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)
