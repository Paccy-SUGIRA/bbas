from django.test import TestCase
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from attendance.models import Course
from django.utils import timezone
import uuid


class StartSessionAdminTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin', password='pass', role='ADMIN')
        self.lect = User.objects.create_user(username='lect', password='pass', role='LECTURER')
        self.course = Course.objects.create(code='C1', name='Course1', lecturer=self.lect)
        self.client = APIClient()

    def test_admin_can_start_session(self):
        self.client.force_authenticate(user=self.admin)
        payload = {
            'course_id': str(self.course.id),
            'duration_minutes': 10,
            'location_lat': 1.0,
            'location_lng': 1.0,
            'location_radius_metres': 50,
            'requires_sign_out': True,
        }
        resp = self.client.post('/api/sessions/start/', payload, format='json')
        self.assertIn(resp.status_code, (200,201))
        data = resp.json()
        self.assertIn('session_id', data)
        self.assertIn('qr_token', data)
        self.assertIn('requires_sign_out', data)
