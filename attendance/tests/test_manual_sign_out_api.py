from django.contrib.auth import get_user_model
from django.test import TestCase
from django.test.utils import override_settings
from rest_framework.test import APIClient
from django.utils import timezone

from attendance.models import Course, Session, AttendanceRecord


class ManualSignOutAPITest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.lecturer = User.objects.create_user(username='lect2', password='pass', role='LECTURER')
        self.student = User.objects.create_user(username='stud2', password='pass', role='STUDENT')
        self.course = Course.objects.create(code='C2', name='Course2', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)
        started = timezone.now()
        expires = started + timezone.timedelta(minutes=30)
        self.session = Session.objects.create(course=self.course, lecturer=self.lecturer, qr_token='token2', scheduled_started_at=started, started_at=started, expires_at=expires, location_lat=0.0, location_lng=0.0, location_radius_metres=100, requires_sign_out=True, is_anchored=True)
        self.att = AttendanceRecord.objects.create(student=self.student, session=self.session, course=self.course, device_fingerprint='fp', location_lat=0.0, location_lng=0.0, blockchain_hash='h')
        self.client = APIClient()

    def test_lecturer_can_sign_out_attendance(self):
        self.client.force_authenticate(user=self.lecturer)
        with override_settings(ALLOWED_HOSTS=['testserver', 'localhost', '127.0.0.1']):
            resp = self.client.post(f'/api/sessions/sign-out/attendance/{self.att.id}/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn('signed_out_at', data)
        self.att.refresh_from_db()
        self.assertIsNotNone(self.att.signed_out_at)

    def test_student_can_sign_out_own_attendance(self):
        # student should be allowed to sign out their own attendance when second-scan is enabled
        self.client.force_authenticate(user=self.student)
        with override_settings(ALLOWED_HOSTS=['testserver', 'localhost', '127.0.0.1']):
            resp = self.client.post(f'/api/sessions/sign-out/attendance/{self.att.id}/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn('signed_out_at', data)
        self.att.refresh_from_db()
        self.assertIsNotNone(self.att.signed_out_at)
