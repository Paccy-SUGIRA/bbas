from django.test import TestCase
from django.core.exceptions import ValidationError
from accounts.models import CustomUser
from attendance.models import Course, AcademicClass, Session, AttendanceRecord
from django.utils import timezone
from datetime import timedelta


class AttendanceModelEnforceClassTests(TestCase):
    def setUp(self):
        # Create lecturer
        self.lecturer = CustomUser.objects.create(username='lect', role='LECTURER')
        # Create students
        self.student_in = CustomUser.objects.create(username='student_in', role='STUDENT')
        self.student_out = CustomUser.objects.create(username='student_out', role='STUDENT')
        # Course and class
        self.course = Course.objects.create(code='TST101', name='Test Course', lecturer=self.lecturer)
        from attendance.models import AcademicDepartment, ProgramOption
        dept = AcademicDepartment.objects.create(code='DPT', name='Dept')
        option = ProgramOption.objects.create(department=dept, name='Default Option', code='DEF')
        self.aclass = AcademicClass.objects.create(name='Cohort A', option=option)
        # Add student_in to class
        self.aclass.students.add(self.student_in)
        # Create session scoped to academic_class
        now = timezone.now()
        self.session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timedelta(hours=1),
            academic_class=self.aclass,
            is_active=True,
            is_anchored=True,
        )

    def test_cannot_create_attendance_for_student_not_in_class(self):
        with self.assertRaises(ValidationError):
            AttendanceRecord.objects.create(
                student=self.student_out,
                session=self.session,
                course=self.course,
                device_fingerprint='fp',
                location_lat=0.0,
                location_lng=0.0,
                blockchain_hash='0'*64,
            )

    def test_can_create_attendance_for_student_in_class(self):
        rec = AttendanceRecord.objects.create(
            student=self.student_in,
            session=self.session,
            course=self.course,
            device_fingerprint='fp',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='1'*64,
        )
        self.assertIsNotNone(rec.id)
