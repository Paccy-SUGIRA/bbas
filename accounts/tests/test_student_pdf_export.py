from django.test import TestCase, Client
from django.urls import reverse
from accounts.models import CustomUser
from attendance.models import Course, Session, AttendanceRecord
from django.utils import timezone


class StudentPDFExportTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.student = CustomUser.objects.create_user(username='stud_pdf', password='pass', role='STUDENT')
        # create a lecturer, a course, a session and an attendance record
        self.lecturer = CustomUser.objects.create_user(username='lect_pdf', password='pass', role='LECTURER')
        now = timezone.now()
        self.course = Course.objects.create(code='CS101', name='Intro', lecturer=self.lecturer)
        self.session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='qr-test-token',
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timezone.timedelta(hours=1),
            is_anchored=True,
            location_lat=0.0,
            location_lng=0.0,
        )
        AttendanceRecord.objects.create(
            session=self.session,
            student=self.student,
            course=self.course,
            submitted_at=now,
            device_fingerprint='test-fp',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='0'*64,
            is_verified=True,
        )

    def test_pdf_export_returns_pdf(self):
        logged_in = self.client.login(username='stud_pdf', password='pass')
        self.assertTrue(logged_in)
        url = reverse('accounts:dashboard_attendance_pdf')
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('application/pdf', resp['Content-Type'])
        self.assertTrue(resp.content.startswith(b'%PDF'), 'Response does not start with PDF header')
