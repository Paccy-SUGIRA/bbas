from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from attendance.models import AcademicDepartment, ProgramOption, AcademicClass


class AdminUserImportAPITest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin_user', password='pass1234', role='ADMIN')
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

        self.dep = AcademicDepartment.objects.create(code='SCI', name='Science')
        opt = ProgramOption.objects.create(department=self.dep, code='SCI-CS', name='Computer Science')
        self.cls = AcademicClass.objects.create(option=opt, name='2026 SCI-A')

    def test_csv_import_creates_students(self):
        csv_content = f"username,password,role,first_name,last_name,class_ids\nstudent_bulk,pass1234,STUDENT,Jane,Doe,{self.cls.id}\n"
        upload = SimpleUploadedFile('students.csv', csv_content.encode('utf-8'), content_type='text/csv')
        response = self.client.post('/accounts/admin/users/import-csv/', {'file': upload}, format='multipart')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['created_count'], 1)

        User = get_user_model()
        student = User.objects.get(username='student_bulk')
        self.assertEqual(student.role, 'STUDENT')
        self.assertTrue(student.classes.filter(id=self.cls.id).exists())

    def test_manage_user_update_and_delete(self):
        User = get_user_model()
        user = User.objects.create_user(username='temp_student', password='pass1234', role='STUDENT')
        user.classes.add(self.cls)
        patch = self.client.patch(f'/accounts/admin/users/manage/{user.id}/', {'first_name': 'Updated', 'role': 'LECTURER', 'department_id': str(self.dep.id)}, format='json')
        self.assertEqual(patch.status_code, 200)

        user.refresh_from_db()
        self.assertEqual(user.first_name, 'Updated')
        self.assertEqual(user.role, 'LECTURER')
        self.assertEqual(user.department_id, self.dep.id)

        delete = self.client.delete(f'/accounts/admin/users/manage/{user.id}/')
        self.assertEqual(delete.status_code, 204)
