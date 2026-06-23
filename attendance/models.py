from django.db import models
from accounts.models import CustomUser
import uuid
from django.core.exceptions import ValidationError


class Course(models.Model):
    """
    Represents an academic course
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255, help_text="Course name")
    code = models.CharField(max_length=20, unique=True, help_text="Course code (e.g., CS101)")
    description = models.TextField(blank=True, null=True)
    lecturer = models.ForeignKey(
        CustomUser,
        on_delete=models.PROTECT,
        related_name='taught_courses',
        limit_choices_to={'role': 'LECTURER'},
        help_text="Lecturer teaching this course"
    )
    enrolled_students = models.ManyToManyField(
        CustomUser,
        related_name='enrolled_courses',
        limit_choices_to={'role': 'STUDENT'},
        help_text="Students enrolled in this course"
    )
    # Link courses to academic classes (cohorts)
    classes = models.ManyToManyField(
        'AcademicClass',
        related_name='courses',
        blank=True,
        help_text="Academic classes/cohorts this course is assigned to"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Course"
        verbose_name_plural = "Courses"
        ordering = ['code']

    def __str__(self):
        return f"{self.code} - {self.name}"


class Session(models.Model):
    """
    Represents an attendance session for a class.
    Sessions are automatically visible based on the timetable schedule.
    The QR code and Geofence coordinates are initialized and locked dynamically 
    the moment the lecturer accesses the active class room page.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='sessions')
    lecturer = models.ForeignKey(
        CustomUser,
        on_delete=models.PROTECT,
        limit_choices_to={'role': 'LECTURER'}
    )
    
    # CHANGED: Allowed null=True/blank=True so the timetable generator script 
    # can safely create upcoming automated records without throwing unique constraint crashes.
    qr_token = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
        help_text="Unique token encoded in QR code. Generated on-the-fly at lecture hour."
    )
    checkout_qr_token = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
        help_text="Optional token encoded in the end-of-session QR code"
    )
    
    # KEEP: Timebounds remain strict to filter active windows on dashboards
    scheduled_started_at = models.DateTimeField(null=True, blank=True, help_text="Scheduled start time for the attendance session")
    started_at = models.DateTimeField(null=True, blank=True, help_text="Actual start time when session was opened/anchored")
    expires_at = models.DateTimeField(null=True, blank=True, help_text="Scheduled expiration time for the session")
    is_active = models.BooleanField(default=True, help_text="Is this session currently active?")
    
    # NEW FLAG: Tells the student submission endpoint whether the geofence baseline 
    # has been established by the lecturer's physical presence yet.
    is_anchored = models.BooleanField(
        default=False, 
        help_text="Designates if the lecturer has physically arrived and initialized the room geofence coordinates."
    )
    
    # KEEP: Location coordinates are nullable, matching your desire to ignore pre-defined data
    location_lat = models.FloatField(null=True, blank=True, help_text="Opportunistic geofence baseline latitude")
    location_lng = models.FloatField(null=True, blank=True, help_text="Opportunistic geofence baseline longitude")
    location_radius_metres = models.IntegerField(
        default=50, # Tightened from 100 to 50 meters for higher security since lecturer location is accurate
        help_text="GPS validation radius in meters centered around the lecturer's device"
    )
    
    academic_class = models.ForeignKey(
        'AcademicClass',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sessions',
        help_text='Academic class/cohort for this session',
    )
    requires_sign_out = models.BooleanField(default=True, help_text="Require students to scan out?")
    created_at = models.DateTimeField(auto_now_add=True)
    closed_at = models.DateTimeField(null=True, blank=True, help_text="When session was manually closed")

    class Meta:
        verbose_name = "Session"
        verbose_name_plural = "Sessions"
        ordering = ['-scheduled_started_at']

    def __str__(self):
        start = self.scheduled_started_at or self.started_at
        return f"{self.course.code} - {start.strftime('%Y-%m-%d %H:%M') if start else 'unscheduled'} (Anchored: {self.is_anchored})"


class CourseSchedule(models.Model):
    """
    Represents a scheduled timetable slot for a course (recurring weekly or single date).
    Used to generate `Session` occurrences for attendance windows.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='schedules')
    lecturer = models.ForeignKey(
        CustomUser,
        on_delete=models.PROTECT,
        related_name='schedules',
        limit_choices_to={'role': 'LECTURER'},
        help_text='Assigned lecturer for this timetable slot',
    )
    # Either use a specific date OR a weekday-based recurring slot
    date = models.DateField(null=True, blank=True, help_text='Optional specific date for one-off slots')
    weekday = models.IntegerField(null=True, blank=True, help_text='0=Monday .. 6=Sunday for recurring weekly slots')
    start_time = models.TimeField(help_text='Local start time for the slot')
    end_time = models.TimeField(help_text='Local end time for the slot')
    # Optional default location for this timetable slot (latitude/longitude)
    location_lat = models.FloatField(null=True, blank=True, help_text='Default latitude for this slot')
    location_lng = models.FloatField(null=True, blank=True, help_text='Default longitude for this slot')
    location_radius_metres = models.IntegerField(default=100, help_text='Default GPS radius in metres')
    created_at = models.DateTimeField(auto_now_add=True)
    academic_class = models.ForeignKey(
        'AcademicClass',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='schedules',
        help_text='Optional academic class/cohort for this schedule'
    )

    class Meta:
        verbose_name = 'Course Schedule'
        verbose_name_plural = 'Course Schedules'
        ordering = ['course', 'weekday', 'start_time']

    def __str__(self):
        if self.date:
            return f"{self.course.code} on {self.date} {self.start_time.strftime('%H:%M')}"
        return f"{self.course.code} (weekday={self.weekday}) {self.start_time.strftime('%H:%M')}"


class AttendanceRecord(models.Model):
    """
    Core attendance record - stored in PostgreSQL
    Each record gets a SHA-256 hash and is anchored to blockchain
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='attendance_records')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='attendance_records')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='attendance_records')
    
    submitted_at = models.DateTimeField(auto_now_add=True, help_text="When attendance was submitted")
    device_fingerprint = models.TextField(help_text="Browser/device fingerprint for verification")
    location_lat = models.FloatField(help_text="GPS latitude at submission")
    location_lng = models.FloatField(help_text="GPS longitude at submission")
    
    # Blockchain linkage
    blockchain_hash = models.CharField(
        max_length=64,
        help_text="SHA-256 hash of this record"
    )
    blockchain_tx_hash = models.CharField(
        max_length=66,
        null=True,
        blank=True,
        help_text="Transaction hash from blockchain"
    )
    is_verified = models.BooleanField(
        default=False,
        help_text="Has the record been verified against blockchain?"
    )
    
    # Sign-out record
    signed_out_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When student signed out (if required)"
    )
    
    class Meta:
        verbose_name = "Attendance Record"
        verbose_name_plural = "Attendance Records"
        unique_together = ('student', 'session')  # One attendance per session
        ordering = ['-submitted_at']

    def __str__(self):
        return f"{self.student.username} - {self.session}"

    def clean(self):
        # Enforce that if the session targets an academic_class, the student must belong to it.
        if getattr(self, 'session', None) and getattr(self.session, 'academic_class', None):
            ac = self.session.academic_class
            if not ac.students.filter(id=self.student_id).exists():
                raise ValidationError('Student is not a member of the session academic_class.')

    def save(self, *args, **kwargs):
        # Run model validation to guard against any code path creating invalid records.
        self.full_clean()
        super().save(*args, **kwargs)


class BlockchainLog(models.Model):
    """
    Tracks blockchain interactions for each attendance record
    """
    STATUS_CHOICES = [
        ('PENDING', 'Pending'),
        ('SUCCESS', 'Success'),
        ('FAILED', 'Failed'),
        ('VERIFIED', 'Verified'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attendance_record = models.OneToOneField(
        AttendanceRecord,
        on_delete=models.CASCADE,
        related_name='blockchain_log'
    )
    tx_hash = models.CharField(
        max_length=66,
        null=True,
        blank=True,
        help_text="Transaction hash"
    )
    block_number = models.IntegerField(null=True, blank=True, help_text="Block number")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PENDING')
    error_message = models.TextField(blank=True, null=True, help_text="Error details if failed")
    anchored_at = models.DateTimeField(auto_now_add=True, help_text="When record was anchored")
    verified_at = models.DateTimeField(null=True, blank=True, help_text="When verification was done")

    class Meta:
        verbose_name = "Blockchain Log"
        verbose_name_plural = "Blockchain Logs"
        ordering = ['-anchored_at']

    def __str__(self):
        return f"{self.attendance_record} - {self.status}"


class AuditLog(models.Model):
    """
    System-wide audit trail for security and compliance
    """
    ACTION_CHOICES = [
        ('LOGIN', 'Login'),
        ('LOGOUT', 'Logout'),
        ('ATTENDANCE_SUBMIT', 'Attendance Submitted'),
        ('ATTENDANCE_VERIFY', 'Attendance Verified'),
        ('SESSION_START', 'Session Started'),
        ('SESSION_END', 'Session Ended'),
        ('DEVICE_BIND_FAIL', 'Device Binding Failed'),
        ('LOCATION_FAIL', 'Location Validation Failed'),
        ('DUPLICATE_SUBMIT', 'Duplicate Submission Attempted'),
        ('USER_CREATE', 'User Created'),
        ('USER_DELETE', 'User Deleted'),
        ('ADMIN_ACTION', 'Admin Action'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        related_name='audit_actions'
    )
    action = models.CharField(max_length=30, choices=ACTION_CHOICES)
    target_model = models.CharField(max_length=50, blank=True, help_text="Model name (e.g., AttendanceRecord)")
    target_id = models.CharField(max_length=100, blank=True, help_text="ID of the affected record")
    description = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, help_text="Browser user agent")

    class Meta:
        verbose_name = "Audit Log"
        verbose_name_plural = "Audit Logs"
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['actor', '-timestamp']),
            models.Index(fields=['action', '-timestamp']),
        ]

    def __str__(self):
        return f"{self.action} by {self.actor} at {self.timestamp}"


class AcademicDepartment(models.Model):
    """Top-level academic department."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, unique=True)

    def __str__(self):
        return f"{self.code} - {self.name}"


class ProgramOption(models.Model):
    """Program option/specialization under a department."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.ForeignKey(AcademicDepartment, on_delete=models.CASCADE, related_name='options')
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20)

    class Meta:
        unique_together = ('department', 'code')

    def __str__(self):
        return f"{self.department.code}/{self.code} - {self.name}"


class AcademicClass(models.Model):
    """Represents a student cohort/class (e.g., Year 2 CS-A)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    option = models.ForeignKey(ProgramOption, on_delete=models.CASCADE, related_name='classes')
    name = models.CharField(max_length=200, help_text='Display name for the class (e.g., 2024 CS-A)')
    students = models.ManyToManyField(CustomUser, related_name='classes', limit_choices_to={'role': 'STUDENT'}, blank=True)
    lecturers = models.ManyToManyField(CustomUser, related_name='class_lecturer_assignments', limit_choices_to={'role': 'LECTURER'}, blank=True)

    def __str__(self):
        return f"{self.option.department.code} - {self.name}"
