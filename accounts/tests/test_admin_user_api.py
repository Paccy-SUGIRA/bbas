from django.test import TestCase
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from attendance.models import AcademicClass, Course


class AdminUserAPITest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_user', password='pass1234', role='ADMIN')
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_create_student_with_class(self):
        # create supporting models
        dep = self.client.post('/api/sessions/admin/departments/', {'code': 'ENG', 'name': 'Engineering'}, format='json')
        dep_id = dep.json()['id']
        opt = self.client.post('/api/sessions/admin/options/', {'department': dep_id, 'code': 'ENG-EE', 'name': 'Electrical'}, format='json')
        opt_id = opt.json()['id']
        cls = self.client.post('/api/sessions/admin/classes/', {'option': opt_id, 'name': '2024 ENG-A'}, format='json')
        class_id = cls.json()['id']

        payload = {'username': 'student_x', 'password': 'pass1234', 'role': 'STUDENT', 'class_ids': [class_id]}
        r = self.client.post('/accounts/admin/users/', payload, format='json')
        self.assertEqual(r.status_code, 201)
        data = r.json()
        self.assertEqual(data['username'], 'student_x')
        self.assertEqual(len(data['classes']), 1)

    def test_create_lecturer_requires_department(self):
        missing = self.client.post('/accounts/admin/users/', {
            'username': 'lect_missing_dept',
            'password': 'pass1234',
            'role': 'LECTURER',
        }, format='json')
        self.assertEqual(missing.status_code, 400)

        dep = self.client.post('/api/sessions/admin/departments/', {'code': 'BUS', 'name': 'Business'}, format='json')
        created = self.client.post('/accounts/admin/users/', {
            'username': 'lect_business',
            'password': 'pass1234',
            'role': 'LECTURER',
            'department_id': dep.json()['id'],
        }, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()['department']['code'], 'BUS')

    def test_create_student_with_class_syncs_class_courses(self):
        User = get_user_model()
        lecturer = User.objects.create_user(username='lect_sync', password='pass1234', role='LECTURER')
        dep = self.client.post('/api/sessions/admin/departments/', {'code': 'SCI', 'name': 'Science'}, format='json')
        opt = self.client.post('/api/sessions/admin/options/', {'department': dep.json()['id'], 'code': 'SCI-MATH', 'name': 'Math'}, format='json')
        cls = self.client.post('/api/sessions/admin/classes/', {'option': opt.json()['id'], 'name': '2026 MATH-A'}, format='json')
        class_id = cls.json()['id']
        academic_class = AcademicClass.objects.get(id=class_id)
        course = Course.objects.create(code='MATH101', name='Calculus', lecturer=lecturer)
        course.classes.add(academic_class)

        r = self.client.post('/accounts/admin/users/', {
            'username': 'student_sync',
            'password': 'pass1234',
            'role': 'STUDENT',
            'class_ids': [class_id],
        }, format='json')

        self.assertEqual(r.status_code, 201)
        self.assertTrue(course.enrolled_students.filter(username='student_sync').exists())

    def test_admin_logout_redirects_to_login(self):
        self.client.logout()
        self.client.login(username='admin_user', password='pass1234')

        response = self.client.post('/accounts/logout/')

        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])
