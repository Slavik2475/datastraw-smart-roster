from django.db import models


class Pod(models.Model):
    """A team of employees with an optional lead."""

    name = models.CharField(max_length=100, unique=True)
    lead_employee = models.ForeignKey(
        "employees.Employee",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="led_pods",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Employee(models.Model):
    name = models.CharField(max_length=150)
    email = models.EmailField(unique=True)
    pod = models.ForeignKey(
        Pod, null=True, blank=True, on_delete=models.SET_NULL, related_name="employees"
    )
    is_pod_lead = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    max_weekly_offs = models.PositiveSmallIntegerField(default=2)
    max_working_days_per_week = models.PositiveSmallIntegerField(default=6)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name
