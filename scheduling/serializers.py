from rest_framework import serializers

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


class WeeklyOffRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = WeeklyOffRule
        fields = ["id", "scope_type", "scope_id", "weekday"]


class PublicHolidaySerializer(serializers.ModelSerializer):
    class Meta:
        model = PublicHoliday
        fields = ["id", "date", "name", "brands"]


class LeaveSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.name", read_only=True)

    class Meta:
        model = Leave
        fields = [
            "id",
            "employee",
            "employee_name",
            "start_date",
            "end_date",
            "status",
            "type",
        ]

    def validate(self, attrs):
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError(
                {"end_date": "End date must not be before start date."}
            )
        return attrs


class CompOffSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.name", read_only=True)

    class Meta:
        model = CompOff
        fields = ["id", "employee", "employee_name", "date", "note", "approved"]


class EmployeeDayStatusSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.name", read_only=True)

    class Meta:
        model = EmployeeDayStatus
        fields = ["id", "employee", "employee_name", "date", "status", "note"]


class RosterEntrySerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.name", read_only=True)
    brand_name = serializers.CharField(source="brand.name", read_only=True)
    process_name = serializers.CharField(source="process.name", read_only=True)
    shift_name = serializers.CharField(source="shift.name", read_only=True)

    class Meta:
        model = RosterEntry
        fields = [
            "id",
            "roster",
            "employee",
            "employee_name",
            "date",
            "brand",
            "brand_name",
            "process",
            "process_name",
            "shift",
            "shift_name",
            "status",
            "is_manual_override",
            "note",
        ]
        # A non-working row (weekly off, leave, ...) may be replaced by a
        # working assignment; the view removes it. Duplicates are checked here
        # instead of relying on the generated unique-together validator so a
        # reassignment can replace an off day.
        validators = []

    def validate(self, attrs):
        roster = attrs.get("roster", getattr(self.instance, "roster", None))
        employee = attrs.get("employee", getattr(self.instance, "employee", None))
        day = attrs.get("date", getattr(self.instance, "date", None))
        status_value = attrs.get("status", getattr(self.instance, "status", None))
        if not (roster and employee and day):
            return attrs
        others = RosterEntry.objects.filter(
            roster=roster, employee=employee, date=day
        )
        if self.instance is not None:
            others = others.exclude(pk=self.instance.pk)
        existing = others.first()
        if existing is not None and not (
            status_value == RosterEntry.WORKING
            and existing.status != RosterEntry.WORKING
        ):
            raise serializers.ValidationError(
                "This employee already has an entry for that date."
            )
        return attrs


class ConflictSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source="brand.name", read_only=True)
    process_name = serializers.CharField(source="process.name", read_only=True)
    employee_name = serializers.CharField(source="employee.name", read_only=True)

    class Meta:
        model = Conflict
        fields = [
            "id",
            "roster",
            "date",
            "brand",
            "brand_name",
            "process",
            "process_name",
            "employee",
            "employee_name",
            "severity",
            "code",
            "message",
            "resolved",
            "ai_explanation",
            "created_at",
        ]


class RosterSerializer(serializers.ModelSerializer):
    label = serializers.CharField(read_only=True)
    entry_count = serializers.IntegerField(read_only=True)
    open_conflicts = serializers.IntegerField(read_only=True)

    class Meta:
        model = Roster
        fields = [
            "id",
            "year",
            "month",
            "version",
            "status",
            "generated_at",
            "label",
            "entry_count",
            "open_conflicts",
        ]
