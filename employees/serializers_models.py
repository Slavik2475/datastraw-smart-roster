from rest_framework import serializers

from .models import Employee, Pod


class PodSerializer(serializers.ModelSerializer):
    class Meta:
        model = Pod
        fields = ["id", "name", "lead_employee"]


class EmployeeSerializer(serializers.ModelSerializer):
    pod_name = serializers.CharField(source="pod.name", read_only=True)

    class Meta:
        model = Employee
        fields = [
            "id",
            "name",
            "email",
            "pod",
            "pod_name",
            "is_pod_lead",
            "active",
            "max_weekly_offs",
            "max_working_days_per_week",
        ]
