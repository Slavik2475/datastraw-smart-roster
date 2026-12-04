from django.contrib import admin

from .models import Employee, Pod


@admin.register(Pod)
class PodAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "lead_employee")
    search_fields = ("name",)


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "email",
        "pod",
        "is_pod_lead",
        "active",
        "max_working_days_per_week",
    )
    list_filter = ("active", "is_pod_lead", "pod")
    search_fields = ("name", "email")
