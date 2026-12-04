"""Seed the demo dataset described in the project plan (Phase 2).

Idempotent: rerunning updates existing rows instead of duplicating them.
``--reset`` deletes the roster/HR data first (auth users are left alone).
"""
from datetime import date

from django.core.management.base import BaseCommand
from django.db import transaction

from brands.models import Assignment, Brand, CoverageRule, OperatingCalendar, Process, Shift
from config.constants import SUNDAY
from employees.models import Employee, Pod
from scheduling.models import CompOff, Leave, PublicHoliday, WeeklyOffRule

POD_NAMES = ["Alpha Pod", "Bravo Pod", "Charlie Pod", "Delta Pod"]

EMPLOYEE_NAMES = [
    "Aarav Mehta", "Bhavna Rao", "Chirag Patel", "Divya Nair", "Eshan Kapoor",
    "Farah Khan", "Gaurav Singh", "Harshita Jain", "Ishaan Verma", "Jaya Iyer",
    "Kabir Malhotra", "Lavanya Menon", "Manav Desai", "Nisha Gupta", "Omkar Joshi",
    "Pooja Shah", "Qasim Ali", "Riya Bose", "Sahil Chopra", "Tara Reddy",
    "Uday Kulkarni", "Vidya Pillai", "Waseem Sheikh", "Yash Agarwal", "Zoya Mirza",
    "Aditi Sharma", "Rohan Das", "Sneha Kulkarni", "Vikram Bhatt", "Neha Sinha",
    "Arjun Rao", "Priya Nambiar", "Kunal Sood", "Meera Krishnan",
]

SINGLE_RESOURCE_BRANDS = [
    "Auralis", "Brightline", "Copperleaf", "Driftwood",
    "Everpeak", "Fernwood", "Granite", "Harbour",
]
MULTI_RESOURCE_BRANDS = ["Indigo", "Juniper"]

DEMO_MONTH = (2025, 6)


class Command(BaseCommand):
    help = "Seed the demo organisation, brands, assignments and availability."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete existing roster/HR demo data before seeding.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if options["reset"]:
            self._reset()

        calendars = self._seed_calendars()
        brands = self._seed_brands(calendars)
        processes = self._seed_processes(brands)
        self._seed_coverage(processes)
        pods = self._seed_pods()
        employees = self._seed_employees(pods)
        self._seed_assignments(brands, processes, employees)
        self._seed_weekly_offs(pods, brands, employees)
        self._seed_holidays(brands)
        self._seed_availability(employees, processes)

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {len(pods)} pods, {len(employees)} employees, "
                f"{len(brands)} brands, {len(processes)} processes "
                f"(demo month {DEMO_MONTH[0]}-{DEMO_MONTH[1]:02d})."
            )
        )

    # --- reset -----------------------------------------------------------
    def _reset(self):
        from scheduling.models import Conflict, Roster, RosterEntry

        Conflict.objects.all().delete()
        RosterEntry.objects.all().delete()
        Roster.objects.all().delete()
        Assignment.objects.all().delete()
        WeeklyOffRule.objects.all().delete()
        PublicHoliday.objects.all().delete()
        Leave.objects.all().delete()
        CompOff.objects.all().delete()
        Employee.objects.all().delete()
        Pod.objects.all().delete()
        Shift.objects.all().delete()
        CoverageRule.objects.all().delete()
        Process.objects.all().delete()
        Brand.objects.all().delete()
        OperatingCalendar.objects.all().delete()
        self.stdout.write("Cleared existing demo data.")

    # --- seed steps ------------------------------------------------------
    def _seed_calendars(self):
        specs = [
            ("All 365 days", OperatingCalendar.ALL_365, []),
            ("Closed on public holidays", OperatingCalendar.NO_PUBLIC_HOLIDAYS, []),
            ("Mon-Sat, closed holidays", OperatingCalendar.NO_SUNDAYS_NO_HOLIDAYS, []),
            ("Weekdays only", OperatingCalendar.CUSTOM, [0, 1, 2, 3, 4]),
        ]
        calendars = {}
        for name, kind, mask in specs:
            calendar, _ = OperatingCalendar.objects.update_or_create(
                name=name, defaults={"type": kind, "weekday_mask": mask}
            )
            calendars[name] = calendar
        return calendars

    def _seed_brands(self, calendars):
        brands = {}
        calendar_names = [
            "All 365 days",
            "Closed on public holidays",
            "Mon-Sat, closed holidays",
        ]
        names = SINGLE_RESOURCE_BRANDS + MULTI_RESOURCE_BRANDS
        for index, name in enumerate(names):
            calendar = calendars[calendar_names[index % len(calendar_names)]]
            brand, _ = Brand.objects.update_or_create(
                name=name, defaults={"calendar": calendar}
            )
            brands[name] = brand
        return brands

    def _seed_processes(self, brands):
        processes = {}
        for name in SINGLE_RESOURCE_BRANDS:
            process, _ = Process.objects.update_or_create(
                brand=brands[name],
                name="Operations",
                defaults={"kind": "OPS", "default_min_staff": 1},
            )
            processes[f"{name}/Operations"] = process
        for name in MULTI_RESOURCE_BRANDS:
            for kind in ("CS", "NDR"):
                process, _ = Process.objects.update_or_create(
                    brand=brands[name],
                    name=kind,
                    defaults={"kind": kind, "default_min_staff": 1},
                )
                processes[f"{name}/{kind}"] = process
        for process in processes.values():
            Shift.objects.update_or_create(
                process=process,
                name="General 09:00-18:00",
                defaults={"start_time": "09:00", "end_time": "18:00"},
            )
        return processes

    def _seed_coverage(self, processes):
        # One rule that forces two people on Sundays for the Indigo CS process.
        CoverageRule.objects.update_or_create(
            process=processes["Indigo/CS"],
            weekday=SUNDAY,
            is_public_holiday=None,
            defaults={"min_staff": 2},
        )
        # Juniper CS keeps two people on public holidays.
        CoverageRule.objects.update_or_create(
            process=processes["Juniper/CS"],
            weekday=None,
            is_public_holiday=True,
            defaults={"min_staff": 2},
        )

    def _seed_pods(self):
        pods = []
        for name in POD_NAMES:
            pod, _ = Pod.objects.update_or_create(name=name)
            pods.append(pod)
        return pods

    def _seed_employees(self, pods):
        employees = []
        for index, name in enumerate(EMPLOYEE_NAMES):
            pod = pods[index % len(pods)]
            email = (
                name.lower().replace(" ", ".") + "@datastraw.example"
            )
            employee, _ = Employee.objects.update_or_create(
                email=email,
                defaults={
                    "name": name,
                    "pod": pod,
                    "active": True,
                    "max_working_days_per_week": 6,
                    "max_weekly_offs": 2,
                },
            )
            employees.append(employee)

        for index, pod in enumerate(pods):
            lead = employees[index]
            lead.is_pod_lead = True
            lead.pod = pod
            lead.save(update_fields=["is_pod_lead", "pod"])
            pod.lead_employee = lead
            pod.save(update_fields=["lead_employee"])
        return employees

    def _seed_assignments(self, brands, processes, employees):
        start = date(2025, 1, 1)
        # 8 single-resource brands: one dedicated employee per brand.
        for index, name in enumerate(SINGLE_RESOURCE_BRANDS):
            Assignment.objects.update_or_create(
                employee=employees[index],
                brand=brands[name],
                process=None,
                start_date=start,
                defaults={"is_primary": True, "end_date": None},
            )
        # Indigo: two employees split across CS and NDR.
        Assignment.objects.update_or_create(
            employee=employees[8], brand=brands["Indigo"], process=processes["Indigo/CS"],
            start_date=start, defaults={"is_primary": True, "end_date": None},
        )
        Assignment.objects.update_or_create(
            employee=employees[9], brand=brands["Indigo"], process=processes["Indigo/NDR"],
            start_date=start, defaults={"is_primary": True, "end_date": None},
        )
        # Juniper: three employees, two of them share CS.
        Assignment.objects.update_or_create(
            employee=employees[10], brand=brands["Juniper"], process=processes["Juniper/CS"],
            start_date=start, defaults={"is_primary": True, "end_date": None},
        )
        Assignment.objects.update_or_create(
            employee=employees[11], brand=brands["Juniper"], process=processes["Juniper/CS"],
            start_date=start, defaults={"is_primary": False, "end_date": None},
        )
        Assignment.objects.update_or_create(
            employee=employees[12], brand=brands["Juniper"], process=processes["Juniper/NDR"],
            start_date=start, defaults={"is_primary": True, "end_date": None},
        )

        # Remaining employees are cross-trained across the brands/processes.
        brand_names = SINGLE_RESOURCE_BRANDS + MULTI_RESOURCE_BRANDS
        multi_keys = [
            key for key in processes if key.split("/")[0] in MULTI_RESOURCE_BRANDS
        ]
        for offset, employee in enumerate(employees[13:33]):
            brand_name = brand_names[offset % len(brand_names)]
            if brand_name in SINGLE_RESOURCE_BRANDS:
                process = None
            else:
                options = [k for k in multi_keys if k.startswith(f"{brand_name}/")]
                process = processes[options[offset % len(options)]]
            Assignment.objects.update_or_create(
                employee=employee,
                brand=brands[brand_name],
                process=process,
                start_date=start,
                defaults={"is_primary": False, "end_date": None},
            )

        # One employee's assignment expired before the demo month.
        Assignment.objects.update_or_create(
            employee=employees[33],
            brand=brands["Harbour"],
            process=None,
            start_date=date(2025, 1, 1),
            defaults={"is_primary": False, "end_date": date(2025, 5, 31)},
        )

    def _seed_weekly_offs(self, pods, brands, employees):
        WeeklyOffRule.objects.update_or_create(
            scope_type=WeeklyOffRule.POD, scope_id=pods[1].id, weekday=5
        )
        for employee in employees[4:6]:
            WeeklyOffRule.objects.update_or_create(
                scope_type=WeeklyOffRule.EMPLOYEE,
                scope_id=employee.id,
                weekday=5,
            )
        WeeklyOffRule.objects.update_or_create(
            scope_type=WeeklyOffRule.BRAND,
            scope_id=brands["Indigo"].id,
            weekday=0,
        )

    def _seed_holidays(self, brands):
        global_holiday, _ = PublicHoliday.objects.update_or_create(
            date=date(2025, 6, 15), name="Company Day"
        )
        global_holiday.brands.clear()
        brand_holiday, _ = PublicHoliday.objects.update_or_create(
            date=date(2025, 6, 20), name="Auralis Foundation Day"
        )
        brand_holiday.brands.set([brands["Auralis"]])
        other, _ = PublicHoliday.objects.update_or_create(
            date=date(2025, 6, 2), name="Regional Holiday"
        )
        other.brands.set([brands["Juniper"], brands["Indigo"]])

    def _seed_availability(self, employees, processes):
        planned = [
            (employees[0], date(2025, 6, 9), date(2025, 6, 11), Leave.APPROVED),
            (employees[3], date(2025, 6, 16), date(2025, 6, 16), Leave.APPROVED),
            (employees[8], date(2025, 6, 23), date(2025, 6, 25), Leave.PENDING),
            (employees[10], date(2025, 6, 5), date(2025, 6, 6), Leave.APPROVED),
            (employees[20], date(2025, 6, 12), date(2025, 6, 12), Leave.SICK),
        ]
        for employee, start, end, status in planned:
            Leave.objects.update_or_create(
                employee=employee,
                start_date=start,
                end_date=end,
                defaults={"status": status, "type": Leave.PLANNED},
            )

        CompOff.objects.update_or_create(
            employee=employees[1],
            date=date(2025, 6, 17),
            defaults={"approved": True, "note": "Weekend deployment"},
        )
        CompOff.objects.update_or_create(
            employee=employees[12],
            date=date(2025, 6, 24),
            defaults={"approved": True, "note": "Month-end support"},
        )
