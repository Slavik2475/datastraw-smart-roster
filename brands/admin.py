from django.contrib import admin

from .models import Assignment, Brand, CoverageRule, OperatingCalendar, Process, Shift


@admin.register(OperatingCalendar)
class OperatingCalendarAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "type", "weekday_mask")
    list_filter = ("type",)


class CoverageRuleInline(admin.TabularInline):
    model = CoverageRule
    extra = 1


@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "calendar")
    list_filter = ("calendar",)
    search_fields = ("name",)


@admin.register(Process)
class ProcessAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "brand", "kind", "calendar", "default_min_staff")
    list_filter = ("brand", "calendar")
    search_fields = ("name", "brand__name")
    inlines = [CoverageRuleInline]


@admin.register(CoverageRule)
class CoverageRuleAdmin(admin.ModelAdmin):
    list_display = ("id", "process", "weekday", "is_public_holiday", "min_staff")
    list_filter = ("process__brand",)


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = ("id", "process", "name", "start_time", "end_time")
    list_filter = ("process__brand",)


@admin.register(Assignment)
class AssignmentAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "employee",
        "brand",
        "process",
        "start_date",
        "end_date",
        "is_primary",
    )
    list_filter = ("brand", "is_primary")
    search_fields = ("employee__name", "brand__name")
    autocomplete_fields = ("employee",)
