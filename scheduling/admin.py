from django.contrib import admin

from .models import (
    CompOff,
    Conflict,
    EmployeeDayStatus,
    Leave,
    PublicHoliday,
    Roster,
    RosterEntry,
    WeeklyOffRule,
)


@admin.register(WeeklyOffRule)
class WeeklyOffRuleAdmin(admin.ModelAdmin):
    list_display = ("id", "scope_type", "scope_id", "weekday")
    list_filter = ("scope_type", "weekday")


@admin.register(PublicHoliday)
class PublicHolidayAdmin(admin.ModelAdmin):
    list_display = ("id", "date", "name")
    filter_horizontal = ("brands",)
    search_fields = ("name",)


@admin.register(Leave)
class LeaveAdmin(admin.ModelAdmin):
    list_display = ("id", "employee", "start_date", "end_date", "status", "type")
    list_filter = ("status", "type")
    search_fields = ("employee__name",)


@admin.register(CompOff)
class CompOffAdmin(admin.ModelAdmin):
    list_display = ("id", "employee", "date", "approved")
    list_filter = ("approved",)


@admin.register(EmployeeDayStatus)
class EmployeeDayStatusAdmin(admin.ModelAdmin):
    list_display = ("id", "employee", "date", "status", "note")
    list_filter = ("status",)


class RosterEntryInline(admin.TabularInline):
    model = RosterEntry
    extra = 0
    raw_id_fields = ("employee", "brand", "process", "shift")


@admin.register(Roster)
class RosterAdmin(admin.ModelAdmin):
    list_display = ("id", "year", "month", "version", "status", "generated_at")
    list_filter = ("status", "year")
    inlines = [RosterEntryInline]


@admin.register(RosterEntry)
class RosterEntryAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "date",
        "employee",
        "brand",
        "process",
        "status",
        "is_manual_override",
    )
    list_filter = ("status", "is_manual_override", "date")
    search_fields = ("employee__name",)


@admin.register(Conflict)
class ConflictAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "date",
        "code",
        "severity",
        "resolved",
        "brand",
        "process",
        "employee",
    )
    list_filter = ("code", "severity", "resolved", "date")
