from django.contrib import admin

from .models import AutomationEvent


@admin.register(AutomationEvent)
class AutomationEventAdmin(admin.ModelAdmin):
    list_display = ("id", "kind", "status", "attempts", "created_at")
    list_filter = ("status", "kind")
    readonly_fields = ("created_at",)
