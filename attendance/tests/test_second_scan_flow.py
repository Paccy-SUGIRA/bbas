from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import FaceProfile
from attendance.models import AttendanceRecord, Course, Session
from attendance.utils import build_dynamic_qr_token


class SecondScanFlowTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_user', password='pass1234', role='ADMIN')
        self.lecturer = User.objects.create_user(username='lecturer_user', password='pass1234', role='LECTURER')
        self.student = User.objects.create_user(username='student_user', password='pass1234', role='STUDENT')
        self.course = Course.objects.create(code='CS201', name='Systems', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)
        FaceProfile.objects.create(user=self.student, descriptor=[0.0] * 128)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.lecturer_client = APIClient()
        self.lecturer_client.force_authenticate(user=self.lecturer)

        self.student_client = APIClient()
        self.student_client.force_authenticate(user=self.student)

    def test_second_scan_updates_attendance_record(self):
        start = self.admin_client.post('/api/sessions/start/', {
            'course_id': str(self.course.id),
            'duration_minutes': 20,
            'location_lat': 10.0,
            'location_lng': 20.0,
            'location_radius_metres': 100,
            'requires_sign_out': False,
        }, format='json')
        self.assertIn(start.status_code, (200, 201))
        payload = start.json()

        checkin = self.student_client.post('/api/sessions/submit/', {
            'qr_token': payload['qr_token'],
            'location_lat': 10.0,
            'location_lng': 20.0,
            'device_fingerprint': 'fp-123',
            'face_descriptor': [0.0] * 128,
        }, format='json')
        self.assertEqual(checkin.status_code, 201)
        attendance_id = checkin.json()['attendance_id']

        enable = self.lecturer_client.post(f"/api/sessions/sign-out/enable/{payload['session_id']}/", format='json')
        self.assertEqual(enable.status_code, 200)
        checkout_token = enable.json()['checkout_qr_token']

        checkout = self.student_client.post('/api/sessions/submit/', {
            'qr_token': checkout_token,
            'location_lat': 10.0,
            'location_lng': 20.0,
            'device_fingerprint': 'fp-123',
            'face_descriptor': [0.0] * 128,
        }, format='json')
        self.assertEqual(checkout.status_code, 200)
        self.assertEqual(checkout.json()['scan_type'], 'CHECKOUT')

        record = AttendanceRecord.objects.get(id=attendance_id)
        self.assertIsNotNone(record.signed_out_at)

    def test_dynamic_checkout_token_allows_second_scan_without_static_checkout_token(self):
        start = self.admin_client.post('/api/sessions/start/', {
            'course_id': str(self.course.id),
            'duration_minutes': 20,
            'location_lat': 10.0,
            'location_lng': 20.0,
            'location_radius_metres': 100,
            'requires_sign_out': True,
        }, format='json')
        self.assertIn(start.status_code, (200, 201))
        payload = start.json()

        checkin = self.student_client.post('/api/sessions/submit/', {
            'qr_token': payload['qr_token'],
            'location_lat': 10.0,
            'location_lng': 20.0,
            'device_fingerprint': 'fp-456',
            'face_descriptor': [0.0] * 128,
        }, format='json')
        self.assertEqual(checkin.status_code, 201)

        session = Session.objects.get(id=payload['session_id'])
        session.started_at = timezone.now() - timedelta(minutes=15)
        session.expires_at = timezone.now() + timedelta(minutes=5)
        session.is_active = True
        session.checkout_qr_token = None
        session.save(update_fields=['started_at', 'expires_at', 'is_active', 'checkout_qr_token'])

        self.assertFalse(session.checkout_qr_token)
        checkout_token = build_dynamic_qr_token(session, now=timezone.now())
        self.assertIsNotNone(checkout_token)

        checkout = self.student_client.post('/api/sessions/submit/', {
            'qr_token': checkout_token,
            'location_lat': 10.0,
            'location_lng': 20.0,
            'device_fingerprint': 'fp-456',
            'face_descriptor': [0.0] * 128,
        }, format='json')
        self.assertEqual(checkout.status_code, 200)
        self.assertEqual(checkout.json()['scan_type'], 'CHECKOUT')

        record = AttendanceRecord.objects.get(student=self.student, session=session)
        self.assertIsNotNone(record.signed_out_at)
