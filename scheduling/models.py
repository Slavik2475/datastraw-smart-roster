from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from config.constants import WEEKDAY_CHOICES


class WeeklyOffRule(models.Model):
    """Weekly off for a scope. Most specific scope wins at resolution time."""

    GLOBAL = "GLOBAL"
    POD = "POD"
    BRAND = "BRAND"
    EMPLOYEE = "EMPLOYEE"
    SCOPE_CHOICES = [
        (GLOBAL, "Global"),
        (POD, "Pod"),
        (BRAND, "Brand"),
        (EMPLOYEE, "Employee"),
    ]

    scope_type = models.CharField(max_length=16, choices=SCOPE_CHOICES, default=GLOBAL)
    scope_id = models.PositiveIntegerField(
        null=True, blank=True, help_text="Pod/Brand/Employee id; blank for GLOBAL."
    )
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAY_CHOICES)

    class Meta:
        ordering = ["scope_type", "scope_id", "weekday"]
        verbose_name = "weekly off rule"
        verbose_name_plural = "weekly off rules"

    def __str__(self):
        return f"{self.scope_type}:{self.scope_id or '-'} off on {dict(WEEKDAY_CHOICES)[self.weekday]}"

    def clean(self):
        if self.scope_type == self.GLOBAL and self.scope_id is not None:
            raise ValidationError({"scope_id": "Global rules must not set a scope id."})
        if self.scope_type != self.GLOBAL and self.scope_id is None:
            raise ValidationError({"scope_id": "This scope type requires a scope id."})


class PublicHoliday(models.Model):
    date = models.DateField()
    name = models.CharField(max_length=120)
    brands = models.ManyToManyField(
        "brands.Brand",
        blank=True,
        related_name="public_holidays",
        help_text="Leave empty for a global holiday.",
    )

    class Meta:
        ordering = ["date"]
        unique_together = [("date", "name")]

    def __str__(self):
        return f"{self.date} {self.name}"


class Leave(models.Model):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    STATUS_CHOICES = [(PENDING, "Pending"), (APPROVED, "Approved"), (REJECTED, "Rejected")]

    PLANNED = "PLANNED"
    SICK = "SICK"
    OTHER = "OTHER"
    TYPE_CHOICES = [(PLANNED, "Planned"), (SICK, "Sick"), (OTHER, "Other")]

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="leaves"
    )
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=PENDING)
    type = models.CharField(max_length=16, choices=TYPE_CHOICES, default=PLANNED)

    class Meta:
        ordering = ["start_date"]

    def __str__(self):
        return f"{self.employee} {self.start_date}-{self.end_date} ({self.status})"

    def clean(self):
        if self.end_date and self.start_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date must not be before start date."})

    def covers(self, date):
        return self.start_date <= date <= self.end_date


class CompOff(models.Model):
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="comp_offs"
    )
    date = models.DateField()
    note = models.CharField(max_length=200, blank=True)
    approved = models.BooleanField(default=False)

    class Meta:
        ordering = ["date"]
        verbose_name = "compensatory off"
        verbose_name_plural = "compensatory offs"

    def __str__(self):
        return f"{self.employee} comp off {self.date}"


class EmployeeDayStatus(models.Model):
    UNAVAILABLE = "UNAVAILABLE"
    BLOCKED = "BLOCKED"
    STATUS_CHOICES = [(UNAVAILABLE, "Unavailable"), (BLOCKED, "Blocked")]

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="day_statuses"
    )
    date = models.DateField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=UNAVAILABLE)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["date"]
        unique_together = [("employee", "date")]
        verbose_name = "employee day status"
        verbose_name_plural = "employee day statuses"

    def __str__(self):
        return f"{self.employee} {self.date}: {self.status}"


class Roster(models.Model):
    DRAFT = "DRAFT"
    GENERATED = "GENERATED"
    PUBLISHED = "PUBLISHED"
    STATUS_CHOICES = [(DRAFT, "Draft"), (GENERATED, "Generated"), (PUBLISHED, "Published")]

    year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField()
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=DRAFT)
    generated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-year", "-month"]
        unique_together = [("year", "month")]

    def __str__(self):
        return f"Roster {self.year}-{self.month:02d} v{self.version} ({self.status})"

    def clean(self):
        if not 1 <= self.month <= 12:
            raise ValidationError({"month": "Month must be between 1 and 12."})

    @property
    def label(self):
        return f"{self.year}-{self.month:02d}"


class RosterEntry(models.Model):
    WORKING = "WORKING"
    WEEKLY_OFF = "WEEKLY_OFF"
    LEAVE = "LEAVE"
    COMP_OFF = "COMP_OFF"
    HOLIDAY = "HOLIDAY"
    STATUS_CHOICES = [
        (WORKING, "Working"),
        (WEEKLY_OFF, "Weekly off"),
        (LEAVE, "Leave"),
        (COMP_OFF, "Comp off"),
        (HOLIDAY, "Holiday"),
    ]

    roster = models.ForeignKey(Roster, on_delete=models.CASCADE, related_name="entries")
    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="roster_entries"
    )
    date = models.DateField()
    brand = models.ForeignKey(
        "brands.Brand", null=True, blank=True, on_delete=models.SET_NULL, related_name="roster_entries"
    )
    process = models.ForeignKey(
        "brands.Process", null=True, blank=True, on_delete=models.SET_NULL, related_name="roster_entries"
    )
    shift = models.ForeignKey(
        "brands.Shift", null=True, blank=True, on_delete=models.SET_NULL, related_name="roster_entries"
    )
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=WORKING)
    is_manual_override = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["date", "employee__name"]
        unique_together = [("roster", "employee", "date")]
        indexes = [
            models.Index(fields=["roster", "date"]),
            models.Index(fields=["roster", "process", "date"]),
        ]

    def __str__(self):
        return f"{self.date} {self.employee} {self.status}"

    def clean(self):
        if self.status == self.WORKING and self.process_id is None:
            raise ValidationError({"process": "A working entry requires a process."})


class Conflict(models.Model):
    MANDATORY = "MANDATORY"
    PREFERENCE = "PREFERENCE"
    WARNING = "WARNING"
    SEVERITY_CHOICES = [
        (MANDATORY, "Mandatory"),
        (PREFERENCE, "Preference"),
        (WARNING, "Warning"),
    ]

    COVERAGE_GAP = "COVERAGE_GAP"
    INSUFFICIENT_STAFF = "INSUFFICIENT_STAFF"
    DOUBLE_BOOKED = "DOUBLE_BOOKED"
    LEAVE_CONFLICT = "LEAVE_CONFLICT"
    WEEKLY_OFF_BLOCKED = "WEEKLY_OFF_BLOCKED"
    OVERLOADED = "OVERLOADED"
    ASSIGNMENT_EXPIRED = "ASSIGNMENT_EXPIRED"
    HOLIDAY_CONFLICT = "HOLIDAY_CONFLICT"
    CODE_CHOICES = [
        (COVERAGE_GAP, "Coverage gap"),
        (INSUFFICIENT_STAFF, "Insufficient staff"),
        (DOUBLE_BOOKED, "Double booked"),
        (LEAVE_CONFLICT, "Leave conflict"),
        (WEEKLY_OFF_BLOCKED, "Weekly off blocked"),
        (OVERLOADED, "Overloaded"),
        (ASSIGNMENT_EXPIRED, "Assignment expired"),
        (HOLIDAY_CONFLICT, "Holiday conflict"),
    ]

    roster = models.ForeignKey(Roster, on_delete=models.CASCADE, related_name="conflicts")
    date = models.DateField()
    brand = models.ForeignKey(
        "brands.Brand", null=True, blank=True, on_delete=models.SET_NULL, related_name="conflicts"
    )
    process = models.ForeignKey(
        "brands.Process", null=True, blank=True, on_delete=models.SET_NULL, related_name="conflicts"
    )
    employee = models.ForeignKey(
        "employees.Employee", null=True, blank=True, on_delete=models.SET_NULL, related_name="conflicts"
    )
    severity = models.CharField(max_length=16, choices=SEVERITY_CHOICES, default=MANDATORY)
    code = models.CharField(max_length=32, choices=CODE_CHOICES)
    message = models.TextField()
    resolved = models.BooleanField(default=False)
    ai_explanation = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["date", "severity", "code"]
        indexes = [models.Index(fields=["roster", "date"])]

    def __str__(self):
        return f"{self.date} {self.code} ({self.severity})"
