from django.contrib.auth import get_user_model
from django.test import TestCase
from django.test.utils import override_settings
from rest_framework.test import APIClient

from attendance.models import AttendanceRecord, Course, Session
from django.utils import timezone


class LecturerDashboardTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.lecturer = User.objects.create_user(username='lecturer_user', password='pass1234', role='LECTURER')
        self.student = User.objects.create_user(username='student_user', password='pass1234', role='STUDENT')
        self.course = Course.objects.create(code='CS301', name='Networks', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)
        now = timezone.now()
        self.session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='checkin-token',
            checkout_qr_token='checkout-token',
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timezone.timedelta(hours=1),
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            requires_sign_out=True,
            is_anchored=True,
        )
        self.upcoming_session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='upcoming-token',
            scheduled_started_at=now + timezone.timedelta(hours=2),
            started_at=now + timezone.timedelta(hours=2),
            expires_at=now + timezone.timedelta(hours=3),
            location_lat=None,
            location_lng=None,
            location_radius_metres=100,
            requires_sign_out=False,
            is_anchored=False,
            is_active=False,
        )
        AttendanceRecord.objects.create(
            student=self.student,
            session=self.session,
            course=self.course,
            device_fingerprint='fp-1',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='abc123',
        )

    def test_dashboard_renders_second_scan_controls(self):
        self.client.force_login(self.lecturer)

        with override_settings(ALLOWED_HOSTS=['testserver', 'localhost', '127.0.0.1']):
            response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Recent Sessions Summary')
        self.assertContains(response, 'attendanceCompletionChart')
        self.assertContains(response, 'Per-course attendance rate')
        self.assertContains(response, 'courseCompletionChart')
        self.assertContains(response, 'Second scan QR')
        self.assertContains(response, 'Second scan enabled')
        self.assertContains(response, 'Live')
        self.assertContains(response, 'Open attendance')
        self.assertContains(response, 'Details')
        self.assertContains(response, 'Complete')
        self.assertContains(response, 'Upcoming Sessions')
        self.assertContains(response, '1 scheduled')

    def test_dashboard_shows_course_attendance_rate_and_course_detail_link(self):
        self.client.force_login(self.lecturer)
        with override_settings(ALLOWED_HOSTS=['testserver', 'localhost', '127.0.0.1']):
            response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '50.0% attendance')
        self.assertContains(response, 'href="/api/sessions/courses/')
        self.assertContains(response, 'Open course')


class LecturerCourseAttendanceAPITest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.lecturer = User.objects.create_user(username='lecturer_metrics', password='pass1234', role='LECTURER')
        self.student = User.objects.create_user(username='student_metrics', password='pass1234', role='STUDENT')
        self.student2 = User.objects.create_user(username='student_metrics2', password='pass1234', role='STUDENT')
        self.course = Course.objects.create(code='CS401', name='Algorithms', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student, self.student2)
        now = timezone.now()
        self.session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='metrics-token',
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timezone.timedelta(hours=1),
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            requires_sign_out=False,
            is_anchored=True,
            is_active=True,
        )
        AttendanceRecord.objects.create(
            student=self.student,
            session=self.session,
            course=self.course,
            device_fingerprint='fp-metrics',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='hash-metrics',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.lecturer)

    def test_lecturer_course_student_attendance_endpoint_returns_session_and_course_data(self):
        response = self.client.get(f'/api/sessions/analytics/lecturer/course/{self.course.id}/students/')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['course_code'], 'CS401')
        self.assertEqual(data['student_count'], 2)
        self.assertIsNotNone(data['active_session'])
        self.assertEqual(data['active_session']['session_id'], str(self.session.id))
        self.assertEqual(len(data['active_session']['students']), 2)
        present = [s for s in data['active_session']['students'] if s['attendance_status'] == 'PRESENT']
        missed = [s for s in data['active_session']['students'] if s['attendance_status'] == 'MISSED']
        self.assertEqual(len(present), 1)
        self.assertEqual(len(missed), 1)
        self.assertEqual(len(data['student_summaries']), 2)
        self.assertEqual({s['rate'] for s in data['student_summaries']}, {100.0, 0.0})
