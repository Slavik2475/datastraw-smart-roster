from datetime import date

import pytest

from brands.models import CoverageRule, OperatingCalendar
from scheduling.models import Conflict, Roster, RosterEntry
from scheduling.services.scheduler import generate_roster

from .conftest import JUNE, make_assignment, make_brand, make_employee, make_process, make_shift


@pytest.fixture
def world(calendar_365):
    calendar = OperatingCalendar.objects.create(
        name="Mon-Sat", type=OperatingCalendar.NO_SUNDAYS_NO_HOLIDAYS
    )
    brand = make_brand("Happy Co", calendar)
    process = make_process(brand)
    make_shift(process)
    employees = [make_employee(f"Happy {index}") for index in range(3)]
    for employee in employees:
        make_assignment(employee, brand, process)
    return brand, process, employees


def test_generation_meets_coverage_every_operating_day(world):
    brand, process, employees = world
    roster = generate_roster(*JUNE)

    assert roster.status == Roster.GENERATED
    assert roster.generated_at is not None
    working = roster.entries.filter(status=RosterEntry.WORKING)
    working_days = {entry.date for entry in working}
    assert len(working) == len(working_days)
    assert date(2025, 6, 1) not in working_days  # Sunday, calendar closed
    assert date(2025, 6, 2) in working_days
    assert working.filter(date=date(2025, 6, 2)).count() == 1
    assert not roster.conflicts.filter(code=Conflict.COVERAGE_GAP).exists()
    assert not roster.conflicts.filter(code=Conflict.INSUFFICIENT_STAFF).exists()


def test_generated_entries_carry_shift_and_statuses(world):
    _brand, process, _employees = world
    roster = generate_roster(*JUNE)
    entry = roster.entries.filter(status=RosterEntry.WORKING).first()
    assert entry.shift is not None
    assert entry.process_id == process.id
    assert entry.brand_id == process.brand_id
    assert roster.entries.filter(status=RosterEntry.WEEKLY_OFF).exists()


def test_approved_leave_is_never_scheduled(world):
    from scheduling.models import Leave

    _brand, _process, employees = world
    employee = employees[0]
    Leave.objects.create(
        employee=employee,
        start_date=date(2025, 6, 2),
        end_date=date(2025, 6, 6),
        status=Leave.APPROVED,
    )
    roster = generate_roster(*JUNE)
    assert not roster.entries.filter(
        employee=employee,
        status=RosterEntry.WORKING,
        date__range=(date(2025, 6, 2), date(2025, 6, 6)),
    ).exists()
    assert roster.entries.filter(
        employee=employee,
        status=RosterEntry.LEAVE,
        date=date(2025, 6, 3),
    ).exists()


def test_shortage_produces_mandatory_conflicts(calendar_365):
    brand = make_brand("Short Co", calendar_365)
    process = make_process(brand, default_min_staff=2)
    make_shift(process)
    employee = make_employee("Only One")
    make_assignment(employee, brand, process)

    roster = generate_roster(*JUNE)
    conflicts = roster.conflicts.filter(code=Conflict.INSUFFICIENT_STAFF)
    assert conflicts.exists()
    assert all(severity == Conflict.MANDATORY for severity in conflicts.values_list("severity", flat=True))
    assert roster.entries.filter(status=RosterEntry.WORKING).exists()


def test_regeneration_bumps_version_without_duplicates(world):
    brand, process, employees = world
    roster = generate_roster(*JUNE)
    count = roster.entries.count()

    # A manual override must survive regeneration.
    entry = roster.entries.filter(status=RosterEntry.WORKING).first()
    entry.is_manual_override = True
    entry.note = "kept"
    entry.save()

    again = generate_roster(*JUNE)
    assert again.version == 2
    assert again.entries.count() == count
    assert again.entries.filter(is_manual_override=True, note="kept").exists()

    discarded = generate_roster(*JUNE, discard_overrides=True)
    assert discarded.version == 3
    assert not discarded.entries.filter(is_manual_override=True).exists()


def test_sunday_coverage_rule_can_force_staff(calendar_365):
    brand = make_brand("Seven Day Co", calendar_365)
    process = make_process(brand)
    make_shift(process)
    CoverageRule.objects.create(process=process, weekday=6, min_staff=1)
    employees = [make_employee(f"Seven {index}") for index in range(2)]
    for employee in employees:
        make_assignment(employee, brand, process)

    roster = generate_roster(*JUNE)
    sundays = [date(2025, 6, 1), date(2025, 6, 8)]
    for sunday in sundays:
        assert roster.entries.filter(
            date=sunday, status=RosterEntry.WORKING
        ).exists() or roster.conflicts.filter(
            date=sunday, code=Conflict.COVERAGE_GAP
        ).exists()
    assert roster.entries.filter(date=date(2025, 6, 1), status=RosterEntry.WORKING).exists()


def test_generation_is_deterministic(world):
    generate_roster(*JUNE)
    first = list(
        Roster.objects.get(year=2025, month=6)
        .entries.filter(status=RosterEntry.WORKING)
        .order_by("date")
        .values_list("date", "employee_id")
    )
    generate_roster(*JUNE, discard_overrides=True)
    second = list(
        Roster.objects.get(year=2025, month=6)
        .entries.filter(status=RosterEntry.WORKING)
        .order_by("date")
        .values_list("date", "employee_id")
    )
    assert first == second
