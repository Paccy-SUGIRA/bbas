from django.contrib.auth import get_user_model
from django.test import TestCase
from django.test.utils import override_settings

from attendance.models import Course


class AdminDashboardManualSessionTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_user', password='pass1234', role='ADMIN')
        self.lecturer = User.objects.create_user(username='lecturer_user', password='pass1234', role='LECTURER')
        self.course = Course.objects.create(code='CS401', name='Databases', lecturer=self.lecturer)

    def test_admin_dashboard_includes_generate_sessions_form(self):
        self.client.force_login(self.admin)

        with override_settings(ALLOWED_HOSTS=['testserver', 'localhost', '127.0.0.1']):
            response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Generate Sessions from Timetable')
        self.assertContains(response, 'generateSessionsForm')
        self.assertContains(response, 'CS401 - Databases')