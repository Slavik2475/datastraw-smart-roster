from rest_framework import serializers, viewsets

from .models import Assignment, Brand, CoverageRule, OperatingCalendar, Process, Shift


class OperatingCalendarSerializer(serializers.ModelSerializer):
    class Meta:
        model = OperatingCalendar
        fields = ["id", "name", "type", "weekday_mask"]


class BrandSerializer(serializers.ModelSerializer):
    calendar_name = serializers.CharField(source="calendar.name", read_only=True)

    class Meta:
        model = Brand
        fields = ["id", "name", "calendar", "calendar_name"]


class ProcessSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source="brand.name", read_only=True)

    class Meta:
        model = Process
        fields = [
            "id",
            "brand",
            "brand_name",
            "kind",
            "name",
            "calendar",
            "default_min_staff",
        ]


class CoverageRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = CoverageRule
        fields = ["id", "process", "weekday", "is_public_holiday", "min_staff"]


class ShiftSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shift
        fields = ["id", "process", "name", "start_time", "end_time"]


class AssignmentSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.name", read_only=True)
    brand_name = serializers.CharField(source="brand.name", read_only=True)
    process_name = serializers.CharField(source="process.name", read_only=True)

    class Meta:
        model = Assignment
        fields = [
            "id",
            "employee",
            "employee_name",
            "brand",
            "brand_name",
            "process",
            "process_name",
            "start_date",
            "end_date",
            "is_primary",
        ]

    def validate(self, attrs):
        brand = attrs.get("brand", getattr(self.instance, "brand", None))
        process = attrs.get("process", getattr(self.instance, "process", None))
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if process and brand and process.brand_id != brand.id:
            raise serializers.ValidationError(
                {"process": "Process must belong to the selected brand."}
            )
        if start and end and end < start:
            raise serializers.ValidationError(
                {"end_date": "End date must not be before start date."}
            )
        return attrs


class OperatingCalendarViewSet(viewsets.ModelViewSet):
    queryset = OperatingCalendar.objects.all()
    serializer_class = OperatingCalendarSerializer


class BrandViewSet(viewsets.ModelViewSet):
    queryset = Brand.objects.select_related("calendar").all()
    serializer_class = BrandSerializer
    filterset_fields = ["calendar"]


class ProcessViewSet(viewsets.ModelViewSet):
    queryset = Process.objects.select_related("brand", "calendar").all()
    serializer_class = ProcessSerializer
    filterset_fields = ["brand", "calendar"]

    def get_queryset(self):
        queryset = super().get_queryset()
        brand = self.request.query_params.get("brand")
        if brand:
            queryset = queryset.filter(brand_id=brand)
        return queryset


class CoverageRuleViewSet(viewsets.ModelViewSet):
    queryset = CoverageRule.objects.select_related("process").all()
    serializer_class = CoverageRuleSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        process = self.request.query_params.get("process")
        if process:
            queryset = queryset.filter(process_id=process)
        return queryset


class ShiftViewSet(viewsets.ModelViewSet):
    queryset = Shift.objects.select_related("process").all()
    serializer_class = ShiftSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        process = self.request.query_params.get("process")
        if process:
            queryset = queryset.filter(process_id=process)
        return queryset


class AssignmentViewSet(viewsets.ModelViewSet):
    queryset = Assignment.objects.select_related("employee", "brand", "process").all()
    serializer_class = AssignmentSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params
        if params.get("employee"):
            queryset = queryset.filter(employee_id=params["employee"])
        if params.get("brand"):
            queryset = queryset.filter(brand_id=params["brand"])
        if params.get("process"):
            queryset = queryset.filter(process_id=params["process"])
        return queryset
