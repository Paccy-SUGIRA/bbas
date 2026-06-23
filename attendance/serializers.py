from rest_framework import serializers

from accounts.models import CustomUser

from .models import Course, AcademicClass
from .models import AcademicDepartment, ProgramOption


class AcademicDepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = AcademicDepartment
        fields = ('id', 'code', 'name')


class ProgramOptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProgramOption
        fields = ('id', 'department', 'code', 'name')


class AcademicClassSerializer(serializers.ModelSerializer):
    students = serializers.PrimaryKeyRelatedField(many=True, queryset=CustomUser.objects.filter(role='STUDENT'), required=False)
    lecturers = serializers.PrimaryKeyRelatedField(many=True, queryset=CustomUser.objects.filter(role='LECTURER'), required=False)

    class Meta:
        model = AcademicClass
        fields = ('id', 'option', 'name', 'students', 'lecturers')


class CourseAssignClassesSerializer(serializers.Serializer):
    course_id = serializers.UUIDField()
    class_ids = serializers.ListField(child=serializers.UUIDField())

    def validate_course_id(self, value):
        try:
            Course.objects.get(id=value)
        except Course.DoesNotExist:
            raise serializers.ValidationError('Course not found')
        return value


class CourseCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    code = serializers.CharField(max_length=20)
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    lecturer_id = serializers.CharField()
    is_active = serializers.BooleanField(required=False, default=True)
    class_ids = serializers.ListField(child=serializers.UUIDField(), required=False)

    def validate_lecturer_id(self, value):
        # Allow either numeric id or username to identify lecturer
        if value is None or (isinstance(value, str) and value.strip() == ''):
            raise serializers.ValidationError('lecturer_id is required')
        # try id lookup
        try:
            # accept numeric strings
            uid = int(value)
            user = CustomUser.objects.filter(id=uid, role='LECTURER').first()
            if not user:
                raise serializers.ValidationError('Lecturer not found by id')
            return uid
        except (ValueError, TypeError):
            # try username lookup
            user = CustomUser.objects.filter(username=value, role='LECTURER').first()
            if not user:
                raise serializers.ValidationError('Lecturer not found by username')
            return user.id

    def validate(self, attrs):
        lecturer_id = attrs.get('lecturer_id')
        class_ids = attrs.get('class_ids') or []
        if not class_ids:
            raise serializers.ValidationError({'class_ids': 'At least one class is required for courses.'})

        lecturer = CustomUser.objects.filter(id=lecturer_id, role='LECTURER').first()
        if not lecturer:
            raise serializers.ValidationError({'lecturer_id': 'Lecturer not found.'})
        if not lecturer.department_id:
            raise serializers.ValidationError({'lecturer_id': 'Lecturer must be assigned to a department before courses can be assigned.'})

        classes = AcademicClass.objects.select_related('option__department').filter(id__in=class_ids)
        if classes.count() != len(set(class_ids)):
            raise serializers.ValidationError({'class_ids': 'One or more classes were not found.'})

        mismatched = [
            cls.name for cls in classes
            if cls.option.department_id != lecturer.department_id
        ]
        if mismatched:
            raise serializers.ValidationError({
                'class_ids': 'Course classes must belong to the lecturer department.'
            })

        return attrs


class SessionCreateSerializer(serializers.Serializer):
    course_id = serializers.UUIDField()
    academic_class_id = serializers.UUIDField(required=False, allow_null=True)
    duration_minutes = serializers.IntegerField(default=15, min_value=1)
    location_lat = serializers.FloatField()
    location_lng = serializers.FloatField()
    location_radius_metres = serializers.IntegerField(default=100)
    requires_sign_out = serializers.BooleanField(required=False, default=True)

    def validate_course_id(self, value):
        try:
            course = Course.objects.get(id=value)
        except Course.DoesNotExist:
            raise serializers.ValidationError("Course not found")
        return value

    def validate_academic_class_id(self, value):
        if value is None:
            return value
        if not AcademicClass.objects.filter(id=value).exists():
            raise serializers.ValidationError('Academic class not found')
        return value

class SubmitAttendanceSerializer(serializers.Serializer):
    qr_token = serializers.CharField(max_length=1024)
    location_lat = serializers.FloatField()
    location_lng = serializers.FloatField()
    device_fingerprint = serializers.CharField(max_length=2048)
    face_descriptor = serializers.ListField(
        child=serializers.FloatField(),
        min_length=128,
        max_length=128,
        help_text='Face descriptor vector computed by face-api.js',
    )
