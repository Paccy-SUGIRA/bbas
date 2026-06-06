from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from rest_framework import serializers
from django.contrib.auth import get_user_model


class AdminUserCreateSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(write_only=True, min_length=6)
    email = serializers.EmailField(required=False, allow_blank=True)
    first_name = serializers.CharField(required=False, allow_blank=True)
    last_name = serializers.CharField(required=False, allow_blank=True)
    role = serializers.ChoiceField(choices=[('ADMIN','ADMIN'),('LECTURER','LECTURER'),('STUDENT','STUDENT')], default='STUDENT')
    department_id = serializers.UUIDField(required=False, allow_null=True)
    class_ids = serializers.ListField(child=serializers.UUIDField(), required=False)

    def validate_username(self, value):
        User = get_user_model()
        if User.objects.filter(username=value).exists():
            raise serializers.ValidationError('Username already exists')
        return value

    def validate(self, attrs):
        role = attrs.get('role', 'STUDENT')
        department_id = attrs.get('department_id')
        class_ids = attrs.get('class_ids') or []

        if role == 'LECTURER':
            if not department_id:
                raise serializers.ValidationError({'department_id': 'Department is required for lecturers.'})
            from attendance.models import AcademicDepartment
            if not AcademicDepartment.objects.filter(id=department_id).exists():
                raise serializers.ValidationError({'department_id': 'Department not found.'})
            attrs['class_ids'] = []
        elif role == 'STUDENT':
            if not class_ids:
                raise serializers.ValidationError({'class_ids': 'At least one class is required for students.'})
            from attendance.models import AcademicClass
            found_count = AcademicClass.objects.filter(id__in=class_ids).count()
            if found_count != len(set(class_ids)):
                raise serializers.ValidationError({'class_ids': 'One or more classes were not found.'})
            attrs['department_id'] = None
        else:
            if department_id:
                from attendance.models import AcademicDepartment
                if not AcademicDepartment.objects.filter(id=department_id).exists():
                    raise serializers.ValidationError({'department_id': 'Department not found.'})
            attrs['class_ids'] = []

        return attrs

    def create(self, validated_data):
        User = get_user_model()
        class_ids = validated_data.pop('class_ids', [])
        department_id = validated_data.pop('department_id', None)
        password = validated_data.pop('password')
        user = User(**validated_data)
        user.department_id = department_id
        user.set_password(password)
        user.save()
        # assign classes if provided
        if user.role == 'STUDENT' and class_ids and hasattr(user, 'classes'):
            from attendance.models import AcademicClass
            classes = AcademicClass.objects.filter(id__in=class_ids)
            user.classes.set(classes)
        return user


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """Extend default token serializer with custom claims."""

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        # Add custom claims
        token['role'] = getattr(user, 'role', None)
        token['full_name'] = user.get_full_name() if hasattr(user, 'get_full_name') else ''
        return token
