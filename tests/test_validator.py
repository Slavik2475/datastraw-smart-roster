from datetime import date

import pytest

from brands.models import OperatingCalendar
from scheduling.models import (
    Conflict,
    Leave,
    PublicHoliday,
    Roster,
    RosterEntry,
)
from scheduling.services.validator import validate_roster

from .conftest import MONDAY, make_assignment, make_brand, make_employee, make_process


@pytest.fixture
def base(calendar_365):
    brand = make_brand("Valid Co", calendar_365)
    process = make_process(brand)
    employee = make_employee("Valid Employee")
    assignment = make_assignment(employee, brand, process)
    roster = Roster.objects.create(year=2025, month=6)
    return roster, brand, process, employee, assignment


def codes(roster):
    return set(roster.conflicts.values_list("code", flat=True))


def test_coverage_gap(base):
    roster, *_ = base
    validate_roster(roster)
    assert Conflict.COVERAGE_GAP in codes(roster)
    assert roster.conflicts.filter(
        code=Conflict.COVERAGE_GAP, severity=Conflict.MANDATORY
    ).exists()


def test_insufficient_staff(base):
    roster, brand, process, employee, assignment = base
    process.default_min_staff = 2
    process.save()
    RosterEntry.objects.create(
        roster=roster,
        employee=employee,
        date=MONDAY,
        brand=brand,
        process=process,
        status=RosterEntry.WORKING,
    )
    validate_roster(roster, dates=[MONDAY])
    assert Conflict.INSUFFICIENT_STAFF in codes(roster)


def test_double_booked(base):
    roster, brand, process, employee, _assignment = base
    first = RosterEntry(roster=roster, employee=employee, date=MONDAY, brand=brand, process=process, status=RosterEntry.WORKING)
    second = RosterEntry(roster=roster, employee=employee, date=MONDAY, brand=brand, process=process, status=RosterEntry.WORKING)
    validate_roster(roster, dates=[MONDAY], entries=[first, second])
    assert Conflict.DOUBLE_BOOKED in codes(roster)


def test_leave_conflict(base):
    roster, brand, process, employee, _assignment = base
    Leave.objects.create(
        employee=employee,
        start_date=MONDAY,
        end_date=MONDAY,
        status=Leave.APPROVED,
    )
    RosterEntry.objects.create(
        roster=roster, employee=employee, date=MONDAY, brand=brand, process=process,
        status=RosterEntry.WORKING,
    )
    validate_roster(roster, dates=[MONDAY])
    assert Conflict.LEAVE_CONFLICT in codes(roster)


def test_weekly_off_blocked(base):
    roster, brand, process, employee, _assignment = base
    sunday = date(2025, 6, 1)
    RosterEntry.objects.create(
        roster=roster, employee=employee, date=sunday, brand=brand, process=process,
        status=RosterEntry.WORKING,
    )
    validate_roster(roster, dates=[sunday])
    assert Conflict.WEEKLY_OFF_BLOCKED in codes(roster)
    assert roster.conflicts.filter(
        code=Conflict.WEEKLY_OFF_BLOCKED, severity=Conflict.PREFERENCE
    ).exists()


def test_overloaded(base):
    roster, brand, process, employee, _assignment = base
    employee.max_working_days_per_week = 5
    employee.save()
    week = [date(2025, 6, day) for day in range(2, 8)]  # Mon-Sat
    for day in week:
        RosterEntry.objects.create(
            roster=roster, employee=employee, date=day, brand=brand, process=process,
            status=RosterEntry.WORKING,
        )
    validate_roster(roster, dates=week)
    assert Conflict.OVERLOADED in codes(roster)


def test_assignment_expired(base):
    roster, brand, process, employee, assignment = base
    assignment.end_date = date(2025, 5, 31)
    assignment.save()
    RosterEntry.objects.create(
        roster=roster, employee=employee, date=MONDAY, brand=brand, process=process,
        status=RosterEntry.WORKING,
    )
    validate_roster(roster, dates=[MONDAY])
    assert Conflict.ASSIGNMENT_EXPIRED in codes(roster)


def test_holiday_conflict(calendar_365):
    closed = OperatingCalendar.objects.create(
        name="Closed holidays", type=OperatingCalendar.NO_PUBLIC_HOLIDAYS
    )
    brand = make_brand("Holiday Valid Co", closed)
    process = make_process(brand)
    employee = make_employee("Holiday Worker")
    make_assignment(employee, brand, process)
    PublicHoliday.objects.create(date=MONDAY, name="Founders Day")
    roster = Roster.objects.create(year=2025, month=6)
    RosterEntry.objects.create(
        roster=roster, employee=employee, date=MONDAY, brand=brand, process=process,
        status=RosterEntry.WORKING,
    )
    validate_roster(roster, dates=[MONDAY])
    assert Conflict.HOLIDAY_CONFLICT in codes(roster)


def test_full_validation_replaces_conflicts(base):
    roster, *_ = base
    validate_roster(roster)
    first_count = roster.conflicts.count()
    validate_roster(roster)
    assert roster.conflicts.count() == first_count
