from datetime import date

import pytest

from brands.models import Assignment, Brand, CoverageRule, OperatingCalendar, Process, Shift
from employees.models import Employee, Pod
from scheduling.services.eligibility import EligibilityContext

# 2025-06-01 is a Sunday; 2025-06-02 is a Monday.
JUNE = (2025, 6)
MONDAY = date(2025, 6, 2)
TUESDAY = date(2025, 6, 3)
SATURDAY = date(2025, 6, 7)
SUNDAY = date(2025, 6, 1)


@pytest.fixture
def calendar_365(db):
    return OperatingCalendar.objects.create(
        name="All 365", type=OperatingCalendar.ALL_365
    )


@pytest.fixture
def brand(calendar_365):
    return Brand.objects.create(name="Acme", calendar=calendar_365)


@pytest.fixture
def process(brand):
    return Process.objects.create(brand=brand, name="Operations", kind="OPS")


@pytest.fixture
def employee(db):
    return Employee.objects.create(
        name="Asha Rao", email="asha@datastraw.example", max_working_days_per_week=6
    )


@pytest.fixture
def assignment(employee, brand, process):
    return Assignment.objects.create(
        employee=employee,
        brand=brand,
        process=process,
        start_date=date(2025, 1, 1),
    )


@pytest.fixture
def context(db):
    return EligibilityContext(date(JUNE[0], JUNE[1], 1), date(JUNE[0], JUNE[1], 30))


def make_employee(name, **kwargs):
    email = name.lower().replace(" ", ".") + "@datastraw.example"
    return Employee.objects.create(name=name, email=email, **kwargs)


def make_brand(name, calendar):
    return Brand.objects.create(name=name, calendar=calendar)


def make_process(brand, name="Operations", **kwargs):
    return Process.objects.create(brand=brand, name=name, **kwargs)


def make_assignment(employee, brand, process=None, start=None, end=None, primary=True):
    return Assignment.objects.create(
        employee=employee,
        brand=brand,
        process=process,
        start_date=start or date(2025, 1, 1),
        end_date=end,
        is_primary=primary,
    )


def make_shift(process):
    return Shift.objects.create(process=process, name="General 09:00-18:00")


def make_rule(process, **kwargs):
    return CoverageRule.objects.create(process=process, **kwargs)


@pytest.fixture
def pod(db):
    return Pod.objects.create(name="Alpha Pod")
