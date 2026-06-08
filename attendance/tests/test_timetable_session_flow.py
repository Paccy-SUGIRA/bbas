from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone
from datetime import timedelta, time

from attendance.models import (
    AcademicClass,
    AcademicDepartment,
    AttendanceRecord,
    Course,
    CourseSchedule,
    ProgramOption,
    Session,
)


class TimetableSessionFlowTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_flow', password='pass1234', role='ADMIN')
        self.lecturer = User.objects.create_user(username='lect_flow', password='pass1234', role='LECTURER')
        self.student = User.objects.create_user(username='student_flow', password='pass1234', role='STUDENT')
        self.course = Course.objects.create(code='CS501', name='Distributed Systems', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)
        self.schedule = CourseSchedule.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            date=timezone.localdate(),
            start_time=timezone.localtime(timezone.now()).time(),
            end_time=timezone.localtime(timezone.now() + timedelta(hours=1)).time(),
            location_radius_metres=100,
        )
        self.admin_client = Client()
        self.admin_client.force_login(self.admin)
        self.lecturer_client = Client()
        self.lecturer_client.force_login(self.lecturer)
        self.student_client = Client()
        self.student_client.force_login(self.student)

    def test_generated_session_can_be_opened_and_marked(self):
        preview = self.admin_client.post('/accounts/dashboard/schedules/generate/run/', {
            'from': str(timezone.localdate()),
            'to': str(timezone.localdate()),
        }, format='json')
        self.assertIn(preview.status_code, (200, 201))

        session = Session.objects.get(course=self.course)
        self.assertFalse(session.is_anchored)
        self.assertIsNone(session.location_lat)
        self.assertIsNone(session.location_lng)

        open_resp = self.lecturer_client.post(f'/api/sessions/open/{session.id}/', {
            'location_lat': 10.0,
            'location_lng': 20.0,
            'location_radius_metres': 100,
        }, format='json')
        self.assertEqual(open_resp.status_code, 200)
        session.refresh_from_db()
        self.assertTrue(session.is_anchored)
        self.assertIsNotNone(session.location_lat)
        self.assertIsNotNone(session.location_lng)

        mark = self.student_client.post('/api/sessions/submit/', {
            'qr_token': session.qr_token,
            'location_lat': 10.0,
            'location_lng': 20.0,
            'device_fingerprint': 'fp-flow-1',
        }, format='json')
        self.assertEqual(mark.status_code, 201)
        data = mark.json()
        self.assertEqual(data['scan_type'], 'CHECKIN')
        record = AttendanceRecord.objects.get(id=data['attendance_id'])
        self.assertEqual(record.course_id, self.course.id)

    def test_class_member_can_submit_attendance_without_direct_course_enrollment(self):
        department = AcademicDepartment.objects.create(code='IT', name='Information Technology')
        option = ProgramOption.objects.create(department=department, code='NET', name='Networking')
        academic_class = AcademicClass.objects.create(option=option, name='Y3 NET')
        academic_class.students.add(self.student)
        self.course.enrolled_students.clear()
        self.course.classes.add(academic_class)

        started = timezone.now()
        session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='class-member-token',
            scheduled_started_at=started,
            started_at=started,
            expires_at=started + timedelta(hours=1),
            location_lat=10.0,
            location_lng=20.0,
            location_radius_metres=100,
            is_anchored=True,
        )

        mark = self.student_client.post('/api/sessions/submit/', {
            'qr_token': session.qr_token,
            'location_lat': 10.0,
            'location_lng': 20.0,
            'device_fingerprint': 'fp-class-member',
        }, format='json')

        self.assertEqual(mark.status_code, 201)
        self.assertTrue(AttendanceRecord.objects.filter(session=session, student=self.student).exists())

    def test_schedule_class_member_can_submit_without_course_class_assignment(self):
        department = AcademicDepartment.objects.create(code='SE', name='Software Engineering')
        option = ProgramOption.objects.create(department=department, code='AI', name='Artificial Intelligence')
        academic_class = AcademicClass.objects.create(option=option, name='Y1 AI')
        academic_class.students.add(self.student)
        self.course.enrolled_students.clear()

        started = timezone.now()
        CourseSchedule.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            academic_class=academic_class,
            date=timezone.localdate(started),
            start_time=timezone.localtime(started).time(),
            end_time=timezone.localtime(started + timedelta(hours=1)).time(),
        )
        session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='schedule-class-member-token',
            scheduled_started_at=started,
            started_at=started,
            expires_at=started + timedelta(hours=1),
            location_lat=10.0,
            location_lng=20.0,
            location_radius_metres=100,
            is_anchored=True,
        )

        mark = self.student_client.post('/api/sessions/submit/', {
            'qr_token': session.qr_token,
            'location_lat': 10.0,
            'location_lng': 20.0,
            'device_fingerprint': 'fp-schedule-class-member',
        }, format='json')

        self.assertEqual(mark.status_code, 201)
        self.assertTrue(AttendanceRecord.objects.filter(session=session, student=self.student).exists())
