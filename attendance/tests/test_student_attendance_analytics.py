from django.test import TestCase
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from django.utils import timezone

from attendance.models import Course, Session, AttendanceRecord


class StudentAttendanceAnalyticsTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.student = User.objects.create_user(username='student_analytics', password='pass1234', role='STUDENT')
        self.lecturer = User.objects.create_user(username='lecturer_analytics', password='pass1234', role='LECTURER')
        self.course = Course.objects.create(code='CS250', name='Data Structures', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)

        started = timezone.now()
        expires = started + timezone.timedelta(hours=1)
        self.session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='analytics-token',
            scheduled_started_at=started,
            started_at=started,
            expires_at=expires,
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            requires_sign_out=False,
            is_anchored=True,
        )
        AttendanceRecord.objects.create(
            student=self.student,
            session=self.session,
            course=self.course,
            device_fingerprint='fp-analytics',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='hash-analytics',
        )

        self.client = APIClient()
        self.client.force_authenticate(user=self.student)

    def test_student_overall_attendance_includes_course_status(self):
        response = self.client.get('/api/sessions/analytics/student/overall/')
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertIn('overall_rate', data)
        self.assertEqual(data['overall_rate'], 100.0)
        self.assertEqual(data['overall_status'], 'EXCELLENT')
        self.assertEqual(data['overall_status_label'], 'Excellent')

        self.assertIn('courses', data)
        self.assertEqual(len(data['courses']), 1)
        course_data = data['courses'][0]
        self.assertEqual(course_data['course_code'], 'CS250')
        self.assertEqual(course_data['rate'], 100.0)
        self.assertEqual(course_data['status'], 'EXCELLENT')
        self.assertEqual(course_data['status_label'], 'Excellent')
        self.assertEqual(course_data['status_class'], 'bg-success')
        self.assertEqual(course_data['total_sessions'], 1)
        self.assertEqual(course_data['score_sum'], 1.0)
        self.assertEqual(course_data['sessions'][0]['attendance_status'], 'PRESENT')

    def test_student_overall_attendance_counts_missed_sessions(self):
        second_session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='analytics-token-2',
            scheduled_started_at=self.session.started_at + timezone.timedelta(hours=2),
            started_at=self.session.started_at + timezone.timedelta(hours=2),
            expires_at=self.session.expires_at + timezone.timedelta(hours=2),
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            requires_sign_out=False,
            is_anchored=True,
        )

        response = self.client.get('/api/sessions/analytics/student/overall/')
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data['overall_rate'], 50.0)
        self.assertEqual(data['total_courses'], 1)
        course_data = data['courses'][0]
        self.assertEqual(course_data['total_sessions'], 2)
        self.assertEqual(course_data['rate'], 50.0)
        self.assertEqual(course_data['score_sum'], 1.0)
        self.assertEqual(len(course_data['sessions']), 2)
        self.assertTrue(any(session['attendance_status'] == 'MISSED' for session in course_data['sessions']))

    def test_student_overall_attendance_handles_course_with_no_sessions(self):
        empty_course = Course.objects.create(code='CS251', name='Algorithms', lecturer=self.lecturer)
        empty_course.enrolled_students.add(self.student)

        response = self.client.get('/api/sessions/analytics/student/overall/')
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertIn('courses', data)
        self.assertEqual(len(data['courses']), 2)
        course_data = next(c for c in data['courses'] if c['course_code'] == 'CS251')
        self.assertEqual(course_data['total_sessions'], 0)
        self.assertEqual(course_data['score_sum'], 0.0)
        self.assertIsNone(course_data['rate'])
        self.assertEqual(course_data['status'], 'NO_DATA')
        self.assertEqual(course_data['status_label'], 'No data')
        self.assertEqual(course_data['sessions'], [])