from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from datetime import time

from attendance.models import AcademicClass, Course, CourseSchedule


class AdminAcademicCrudAPITest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_user', password='pass1234', role='ADMIN')
        self.lecturer = User.objects.create_user(username='lecturer_user', password='pass1234', role='LECTURER')
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_department_option_class_crud(self):
        dep = self.client.post('/api/sessions/admin/departments/', {'code': 'ENG', 'name': 'Engineering'}, format='json')
        self.assertEqual(dep.status_code, 201)
        dep_id = dep.json()['id']

        dep_patch = self.client.patch(f'/api/sessions/admin/departments/{dep_id}/', {'name': 'Engineering and Tech'}, format='json')
        self.assertEqual(dep_patch.status_code, 200)
        self.assertEqual(dep_patch.json()['name'], 'Engineering and Tech')

        opt = self.client.post('/api/sessions/admin/options/', {'department': dep_id, 'code': 'ENG-EE', 'name': 'Electrical'}, format='json')
        self.assertEqual(opt.status_code, 201)
        opt_id = opt.json()['id']

        cls = self.client.post('/api/sessions/admin/classes/', {'option': opt_id, 'name': '2026 ENG-A'}, format='json')
        self.assertEqual(cls.status_code, 201)
        cls_id = cls.json()['id']

        cls_patch = self.client.patch(f'/api/sessions/admin/classes/{cls_id}/', {'name': '2026 ENG-B'}, format='json')
        self.assertEqual(cls_patch.status_code, 200)
        self.assertEqual(cls_patch.json()['name'], '2026 ENG-B')

        cls_delete = self.client.delete(f'/api/sessions/admin/classes/{cls_id}/')
        self.assertEqual(cls_delete.status_code, 204)

    def test_course_create_update_delete(self):
        dep = self.client.post('/api/sessions/admin/departments/', {'code': 'CS', 'name': 'Computer Science'}, format='json')
        self.lecturer.department_id = dep.json()['id']
        self.lecturer.save(update_fields=['department'])
        opt = self.client.post('/api/sessions/admin/options/', {'department': dep.json()['id'], 'code': 'CS-SE', 'name': 'Software Engineering'}, format='json')
        cls = self.client.post('/api/sessions/admin/classes/', {'option': opt.json()['id'], 'name': 'CS I'}, format='json')
        class_id = cls.json()['id']
        create = self.client.post('/api/sessions/courses/create/', {
            'code': 'CS101',
            'name': 'Intro to Computing',
            'description': 'Basics',
            'lecturer_id': 'lecturer_user',
            'is_active': True,
            'class_ids': [class_id],
        }, format='json')
        self.assertEqual(create.status_code, 201)
        course_id = create.json()['course']['id']

        patch = self.client.patch(f'/api/sessions/courses/{course_id}/', {
            'name': 'Intro to Computing II',
            'lecturer_id': 'lecturer_user',
            'is_active': False,
        }, format='json')
        self.assertEqual(patch.status_code, 200)
        self.assertEqual(patch.json()['name'], 'Intro to Computing II')
        self.assertFalse(patch.json()['is_active'])

        delete = self.client.delete(f'/api/sessions/courses/{course_id}/')
        self.assertEqual(delete.status_code, 204)

    def test_course_create_with_classes_syncs_students_and_explorer(self):
        User = get_user_model()
        student = User.objects.create_user(username='student_class_admin', password='pass1234', role='STUDENT')
        dep = self.client.post('/api/sessions/admin/departments/', {'code': 'IT', 'name': 'Information Technology'}, format='json')
        self.lecturer.department_id = dep.json()['id']
        self.lecturer.save(update_fields=['department'])
        opt = self.client.post('/api/sessions/admin/options/', {'department': dep.json()['id'], 'code': 'IT-SD', 'name': 'Software Development'}, format='json')
        cls = self.client.post('/api/sessions/admin/classes/', {'option': opt.json()['id'], 'name': 'IT I'}, format='json')
        class_id = cls.json()['id']
        academic_class = AcademicClass.objects.get(id=class_id)
        academic_class.students.add(student)

        create = self.client.post('/api/sessions/courses/create/', {
            'code': 'IT101',
            'name': 'Programming',
            'description': 'Intro',
            'lecturer_id': 'lecturer_user',
            'is_active': True,
            'class_ids': [class_id],
        }, format='json')

        self.assertEqual(create.status_code, 201)
        course = Course.objects.get(id=create.json()['course']['id'])
        self.assertTrue(course.classes.filter(id=class_id).exists())
        self.assertTrue(course.enrolled_students.filter(id=student.id).exists())

        explorer = self.client.get(f'/api/sessions/admin/explorer/courses/?class={class_id}')
        self.assertEqual(explorer.status_code, 200)
        self.assertEqual(explorer.json()[0]['code'], 'IT101')

    def test_explorer_includes_schedule_assigned_classes(self):
        dep = self.client.post('/api/sessions/admin/departments/', {'code': 'CS', 'name': 'Computer Science'}, format='json')
        opt = self.client.post('/api/sessions/admin/options/', {'department': dep.json()['id'], 'code': 'CS-AI', 'name': 'AI'}, format='json')
        cls = self.client.post('/api/sessions/admin/classes/', {'option': opt.json()['id'], 'name': 'CS I'}, format='json')
        class_id = cls.json()['id']
        course = Course.objects.create(code='CS201', name='Machine Learning', lecturer=self.lecturer)
        CourseSchedule.objects.create(
            course=course,
            lecturer=self.lecturer,
            academic_class_id=class_id,
            date='2026-06-05',
            start_time=time(9, 0),
            end_time=time(10, 0),
        )

        explorer = self.client.get(f'/api/sessions/admin/explorer/courses/?class={class_id}')

        self.assertEqual(explorer.status_code, 200)
        self.assertEqual(explorer.json()[0]['code'], 'CS201')
        self.assertEqual(explorer.json()[0]['classes'][0]['name'], 'CS I')
