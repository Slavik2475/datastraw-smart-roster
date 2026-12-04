from datetime import date

import pytest

from brands.models import CoverageRule, OperatingCalendar, Process
from config.constants import SATURDAY, SUNDAY
from scheduling.models import (
    CompOff,
    EmployeeDayStatus,
    Leave,
    PublicHoliday,
    WeeklyOffRule,
)
from scheduling.services.eligibility import EligibilityContext

from .conftest import MONDAY, TUESDAY, make_assignment, make_brand, make_employee, make_process


def test_inactive_employee_is_not_eligible(employee, brand, process, assignment, context):
    employee.active = False
    employee.save()
    result = context.check(employee, MONDAY, brand, process)
    assert not result.eligible
    assert "inactive" in result.reasons


def test_assignment_must_be_within_dates(employee, brand, process, assignment):
    def fresh():
        return EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))

    assignment.end_date = date(2025, 6, 5)
    assignment.save()
    assert fresh().check(employee, MONDAY, brand, process).eligible
    after = fresh().check(employee, date(2025, 6, 6), brand, process)
    assert "no_assignment" in after.reasons

    assignment.start_date = date(2025, 6, 10)
    assignment.end_date = None
    assignment.save()
    before = fresh().check(employee, MONDAY, brand, process)
    assert "no_assignment" in before.reasons


def test_assignment_process_must_match(employee, brand, process, assignment):
    other = Process.objects.create(brand=brand, name="NDR")
    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))
    result = context.check(employee, MONDAY, brand, other)
    assert "no_assignment" in result.reasons


def test_approved_leave_blocks_pending_does_not(
    employee, brand, process, assignment
):
    def fresh():
        return EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))

    leave = Leave.objects.create(
        employee=employee,
        start_date=MONDAY,
        end_date=MONDAY,
        status=Leave.APPROVED,
    )
    assert "leave" in fresh().check(employee, MONDAY, brand, process).reasons

    leave.status = Leave.PENDING
    leave.save()
    assert fresh().check(employee, MONDAY, brand, process).eligible


def test_comp_off_and_day_status_block(employee, brand, process, assignment):
    def fresh():
        return EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))

    CompOff.objects.create(employee=employee, date=MONDAY, approved=True)
    assert "comp_off" in fresh().check(employee, MONDAY, brand, process).reasons

    EmployeeDayStatus.objects.create(employee=employee, date=TUESDAY)
    assert "unavailable" in fresh().check(employee, TUESDAY, brand, process).reasons


def test_weekly_off_resolution_employee_beats_brand_and_global(
    employee, brand, process, assignment, pod
):
    employee.pod = pod
    employee.save()
    brand.calendar = OperatingCalendar.objects.create(
        name="Mon-Sat", type=OperatingCalendar.NO_SUNDAYS_NO_HOLIDAYS
    )
    brand.save()

    WeeklyOffRule.objects.create(scope_type=WeeklyOffRule.GLOBAL, weekday=SATURDAY)
    WeeklyOffRule.objects.create(
        scope_type=WeeklyOffRule.BRAND, scope_id=brand.id, weekday=0
    )
    WeeklyOffRule.objects.create(
        scope_type=WeeklyOffRule.POD, scope_id=pod.id, weekday=1
    )
    WeeklyOffRule.objects.create(
        scope_type=WeeklyOffRule.EMPLOYEE, scope_id=employee.id, weekday=SUNDAY
    )
    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))
    weekdays, source = context.resolved_weekly_offs(employee, brand.id)
    assert source == "employee"
    assert weekdays == {SUNDAY}
    assert context.is_weekly_off(employee, date(2025, 6, 1), brand.id)
    assert not context.is_weekly_off(employee, date(2025, 6, 7), brand.id)


def test_weekly_off_falls_back_to_pod_then_global(employee, brand, process, pod):
    employee.pod = pod
    employee.save()
    WeeklyOffRule.objects.create(
        scope_type=WeeklyOffRule.POD, scope_id=pod.id, weekday=SATURDAY
    )
    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))
    assert context.resolved_weekly_offs(employee, brand.id) == ({SATURDAY}, "pod")

    WeeklyOffRule.objects.all().delete()
    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))
    assert context.resolved_weekly_offs(employee, brand.id) == ({SUNDAY}, "default")


def test_process_calendar_override_wins_over_brand(calendar_365):
    brand = make_brand("Override Co", calendar_365)
    weekday_calendar = OperatingCalendar.objects.create(
        name="Weekdays", type=OperatingCalendar.CUSTOM, weekday_mask=[0, 1, 2, 3, 4]
    )
    process = make_process(brand, calendar=weekday_calendar)
    employee = make_employee("Ira Sen")
    make_assignment(employee, brand, process)
    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))

    assert context.operates(process, MONDAY)
    assert not context.operates(process, date(2025, 6, 7))  # Saturday
    assert "calendar_closed" in context.check(
        employee, date(2025, 6, 7), brand, process
    ).reasons


def test_global_and_brand_holidays(calendar_365):
    holiday_calendar = OperatingCalendar.objects.create(
        name="No holidays", type=OperatingCalendar.NO_PUBLIC_HOLIDAYS
    )
    brand = make_brand("Holiday Co", holiday_calendar)
    other = make_brand("Other Co", calendar_365)
    process = make_process(brand)
    other_process = make_process(other)
    employee = make_employee("Holiday Employee")
    make_assignment(employee, brand, process)
    make_assignment(employee, brand, other_process)

    global_holiday = PublicHoliday.objects.create(date=MONDAY, name="Company Day")
    brand_holiday = PublicHoliday.objects.create(date=TUESDAY, name="Brand Day")
    brand_holiday.brands.add(brand)

    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))
    assert context.is_holiday(MONDAY, brand.id)
    assert context.is_holiday(MONDAY, other.id)
    assert not context.operates(process, MONDAY)
    assert not context.operates(process, TUESDAY)
    assert context.operates(other_process, TUESDAY)
    assert "calendar_closed" in context.check(
        employee, MONDAY, brand, process
    ).reasons

    global_holiday.delete()
    brand_holiday.delete()


def test_coverage_rule_sunday_override(employee, brand, process, assignment):
    CoverageRule.objects.create(process=process, weekday=SUNDAY, min_staff=2)
    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))
    assert context.required_staff(process, date(2025, 6, 1)) == 2
    assert context.required_staff(process, MONDAY) == process.default_min_staff


def test_busy_employee_cannot_be_booked_twice(
    employee, brand, process, assignment, context
):
    result = context.check(
        employee, MONDAY, brand, process, busy_employee_ids={employee.id}
    )
    assert "double_booked" in result.reasons


def test_weekly_limit_blocks_extra_day(employee, brand, process, assignment, context):
    employee.max_working_days_per_week = 5
    employee.save()
    result = context.check(
        employee, MONDAY, brand, process, weekly_workdays=5
    )
    assert "overloaded" in result.reasons


def test_closed_calendar_has_zero_requirement(calendar_365):
    brand = make_brand("Closed Co", calendar_365)
    closed = OperatingCalendar.objects.create(
        name="Closed Sundays", type=OperatingCalendar.NO_SUNDAYS_NO_HOLIDAYS
    )
    brand.calendar = closed
    brand.save()
    process = make_process(brand)
    context = EligibilityContext(date(2025, 6, 1), date(2025, 6, 30))
    assert context.required_staff(process, date(2025, 6, 1)) == 0
