from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from attendance.models import Course, Session, AttendanceRecord


class DashboardMetricsTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.lecturer = User.objects.create_user(username='lecturer_metrics', password='pass1234', role='LECTURER')
        self.student = User.objects.create_user(username='student_metrics', password='pass1234', role='STUDENT')
        self.course = Course.objects.create(code='CS401', name='Algorithms', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)

    def test_lecturer_dashboard_metrics_reports_full_attendance_rate(self):
        now = timezone.now()
        session = Session.objects.create(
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
        )
        AttendanceRecord.objects.create(
            student=self.student,
            session=session,
            course=self.course,
            device_fingerprint='fp-metrics',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='hash-metrics',
        )

        self.client.force_login(self.lecturer)
        response = self.client.get('/accounts/dashboard/metrics/')

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('per_course', data)
        self.assertEqual(len(data['per_course']), 1)

        course_data = data['per_course'][0]
        self.assertEqual(course_data['code'], 'CS401')
        self.assertEqual(course_data['enrolled'], 1)
        self.assertEqual(course_data['attendance_rate'], 100.0)
        self.assertEqual(course_data['attendance_summary'], '100.0% attendance')
        self.assertEqual(course_data['attended_distinct'], 1)
        self.assertEqual(len(data['sessions']), 1)
        self.assertEqual(data['sessions'][0]['attendance_rate'], 100.0)

    def test_lecturer_dashboard_metrics_reports_partial_mark_for_sign_out_sessions(self):
        now = timezone.now()
        session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='metrics-partial-token',
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timezone.timedelta(hours=1),
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            requires_sign_out=True,
            is_anchored=True,
        )
        AttendanceRecord.objects.create(
            student=self.student,
            session=session,
            course=self.course,
            device_fingerprint='fp-metrics-partial',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='hash-metrics-partial',
        )

        self.client.force_login(self.lecturer)
        response = self.client.get('/accounts/dashboard/metrics/')

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn('per_course', data)
        self.assertEqual(len(data['per_course']), 1)

        course_data = data['per_course'][0]
        self.assertEqual(course_data['attendance_rate'], 50.0)
        self.assertEqual(course_data['attendance_summary'], '50.0% attendance')
        self.assertEqual(data['sessions'][0]['attendance_rate'], 50.0)
