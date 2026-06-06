from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from attendance.models import AttendanceRecord, Course


class SecondScanFlowTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_user', password='pass1234', role='ADMIN')
        self.lecturer = User.objects.create_user(username='lecturer_user', password='pass1234', role='LECTURER')
        self.student = User.objects.create_user(username='student_user', password='pass1234', role='STUDENT')
        self.course = Course.objects.create(code='CS201', name='Systems', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)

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
        }, format='json')
        self.assertEqual(checkout.status_code, 200)
        self.assertEqual(checkout.json()['scan_type'], 'CHECKOUT')

        record = AttendanceRecord.objects.get(id=attendance_id)
        self.assertIsNotNone(record.signed_out_at)