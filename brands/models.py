from django.core.exceptions import ValidationError
from django.db import models

from config.constants import WEEKDAY_CHOICES


class OperatingCalendar(models.Model):
    """Defines the days a brand/process may operate.

    ``weekday_mask`` is a list of ISO weekday numbers (0=Monday ... 6=Sunday)
    that are worked when ``type == CUSTOM``.
    """

    ALL_365 = "ALL_365"
    NO_PUBLIC_HOLIDAYS = "NO_PUBLIC_HOLIDAYS"
    NO_SUNDAYS_NO_HOLIDAYS = "NO_SUNDAYS_NO_HOLIDAYS"
    CUSTOM = "CUSTOM"
    TYPE_CHOICES = [
        (ALL_365, "Open all 365 days"),
        (NO_PUBLIC_HOLIDAYS, "Closed on public holidays"),
        (NO_SUNDAYS_NO_HOLIDAYS, "Closed Sundays and public holidays"),
        (CUSTOM, "Custom weekday mask"),
    ]

    name = models.CharField(max_length=100, unique=True)
    type = models.CharField(max_length=32, choices=TYPE_CHOICES, default=ALL_365)
    weekday_mask = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.get_type_display()})"

    def allows_weekday(self, weekday):
        if self.type != self.CUSTOM:
            return True
        return weekday in (self.weekday_mask or [])


class Brand(models.Model):
    name = models.CharField(max_length=120, unique=True)
    calendar = models.ForeignKey(
        OperatingCalendar, on_delete=models.PROTECT, related_name="brands"
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Process(models.Model):
    brand = models.ForeignKey(Brand, on_delete=models.CASCADE, related_name="processes")
    kind = models.CharField(
        max_length=60,
        blank=True,
        help_text="Process category, e.g. CS, NDR, Sales.",
    )
    name = models.CharField(max_length=120)
    calendar = models.ForeignKey(
        OperatingCalendar,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="processes",
        help_text="Optional process override of the brand calendar.",
    )
    default_min_staff = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["brand__name", "name"]
        unique_together = [("brand", "name")]

    def __str__(self):
        return f"{self.brand.name} / {self.name}"

    @property
    def effective_calendar(self):
        return self.calendar or self.brand.calendar


class CoverageRule(models.Model):
    """Staffing requirement for a process.

    A rule matches a date when its non-null fields match: ``weekday`` compares
    with the ISO weekday, ``is_public_holiday`` with whether the date is a
    holiday for the brand. Nulls act as wildcards; the most specific matching
    rule wins.
    """

    process = models.ForeignKey(
        Process, on_delete=models.CASCADE, related_name="coverage_rules"
    )
    weekday = models.PositiveSmallIntegerField(null=True, blank=True, choices=WEEKDAY_CHOICES)
    is_public_holiday = models.BooleanField(null=True, blank=True)
    min_staff = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["process", "weekday"]
        verbose_name = "coverage rule"
        verbose_name_plural = "coverage rules"

    def __str__(self):
        target = []
        if self.weekday is not None:
            target.append(dict(WEEKDAY_CHOICES)[self.weekday])
        if self.is_public_holiday is not None:
            target.append("holiday" if self.is_public_holiday else "non-holiday")
        return f"{self.process}: {'/'.join(target) or 'default'} -> {self.min_staff}"

    @property
    def specificity(self):
        return (self.weekday is not None) + (self.is_public_holiday is not None)


class Shift(models.Model):
    process = models.ForeignKey(Process, on_delete=models.CASCADE, related_name="shifts")
    name = models.CharField(max_length=80, default="General 09:00-18:00")
    start_time = models.TimeField(default="09:00")
    end_time = models.TimeField(default="18:00")

    class Meta:
        ordering = ["process", "start_time"]

    def __str__(self):
        return f"{self.process}: {self.name}"


class Assignment(models.Model):
    """Time-bound employee assignment to a brand and optional process.

    ``process`` null means "any process on this brand" (the single-resource
    case where one employee covers the whole brand).
    """

    employee = models.ForeignKey(
        "employees.Employee", on_delete=models.CASCADE, related_name="assignments"
    )
    brand = models.ForeignKey(Brand, on_delete=models.CASCADE, related_name="assignments")
    process = models.ForeignKey(
        Process, null=True, blank=True, on_delete=models.CASCADE, related_name="assignments"
    )
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    is_primary = models.BooleanField(default=True)

    class Meta:
        ordering = ["employee", "start_date"]
        indexes = [models.Index(fields=["brand", "process"])]

    def __str__(self):
        target = self.process.name if self.process else "all processes"
        return f"{self.employee} -> {self.brand.name} / {target}"

    def clean(self):
        if self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date must not be before start date."})
        if self.process and self.brand_id and self.process.brand_id != self.brand_id:
            raise ValidationError({"process": "Process must belong to the selected brand."})

    def is_valid_on(self, date):
        return self.start_date <= date and (self.end_date is None or date <= self.end_date)
