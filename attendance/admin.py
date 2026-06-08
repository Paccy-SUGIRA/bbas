from django.contrib import admin
from .models import Course, Session, AttendanceRecord, BlockchainLog, AuditLog
from .models import AcademicDepartment, ProgramOption, AcademicClass


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
	list_display = ('code', 'name', 'lecturer', 'is_active', 'created_at')
	search_fields = ('code', 'name')

@admin.register(__import__('attendance').models.CourseSchedule if hasattr(__import__('attendance').models, 'CourseSchedule') else object)
class CourseScheduleAdmin(admin.ModelAdmin):
	list_display = ('course', 'lecturer', 'date', 'weekday', 'start_time', 'end_time')
	list_filter = ('weekday', 'course')
	search_fields = ('course__code', 'course__name', 'lecturer__username')


@admin.register(Session)
class SessionAdmin(admin.ModelAdmin):
    list_display = ('id', 'course', 'lecturer', 'scheduled_started_at', 'expires_at', 'is_anchored')
    list_filter = ('is_anchored', 'course')
    search_fields = ('qr_token',)


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
	list_display = ('id', 'student', 'session', 'submitted_at', 'blockchain_hash', 'is_verified')
	list_filter = ('is_verified',)
	search_fields = ('student__username', 'blockchain_hash')


@admin.register(BlockchainLog)
class BlockchainLogAdmin(admin.ModelAdmin):
	list_display = ('attendance_record', 'tx_hash', 'status', 'block_number', 'anchored_at')
	list_filter = ('status',)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
	list_display = ('action', 'actor', 'timestamp', 'ip_address')
	list_filter = ('action',)


@admin.register(AcademicDepartment)
class AcademicDepartmentAdmin(admin.ModelAdmin):
	list_display = ('code', 'name')
	search_fields = ('code', 'name')


@admin.register(ProgramOption)
class ProgramOptionAdmin(admin.ModelAdmin):
	list_display = ('code', 'name', 'department')
	list_filter = ('department',)


@admin.register(AcademicClass)
class AcademicClassAdmin(admin.ModelAdmin):
	list_display = ('name', 'option')
	filter_horizontal = ('students', 'lecturers')

