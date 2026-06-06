from django.test import TestCase
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from attendance.models import Course, AcademicDepartment, ProgramOption, AcademicClass


class AdminAPITest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_test', password='pass1234', role='ADMIN')
        self.lect = User.objects.create_user(username='lect_test', password='pass1234', role='LECTURER')
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_full_admin_flow(self):
        # Create department
        r = self.client.post('/api/sessions/admin/departments/', {'code': 'CS', 'name': 'Computer Science'}, format='json')
        self.assertEqual(r.status_code, 201)
        dep_id = r.json()['id']
        self.lect.department_id = dep_id
        self.lect.save(update_fields=['department'])

        # Create option
        r = self.client.post('/api/sessions/admin/options/', {'department': dep_id, 'code': 'CSFT', 'name': 'Software Eng'}, format='json')
        self.assertEqual(r.status_code, 201)
        opt_id = r.json()['id']

        # Create class
        r = self.client.post('/api/sessions/admin/classes/', {'option': opt_id, 'name': '2024 CS-A'}, format='json')
        self.assertEqual(r.status_code, 201)
        class_id = r.json()['id']

        # Create course
        r = self.client.post('/api/sessions/courses/create/', {'code': 'CS101', 'name': 'Intro', 'lecturer_id': self.lect.id, 'class_ids': [class_id]}, format='json')
        self.assertIn(r.status_code, (200, 201))
        course_id = r.json()['course']['id']

        # Assign class to course
        r = self.client.post('/api/sessions/admin/courses/assign-classes/', {'course_id': course_id, 'class_ids': [class_id]}, format='json')
        self.assertEqual(r.status_code, 200)
        c = Course.objects.get(id=course_id)
        self.assertTrue(any(str(cl.id) == class_id for cl in c.classes.all()))
