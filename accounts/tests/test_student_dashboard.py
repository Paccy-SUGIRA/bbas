from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from attendance.models import (
    AcademicClass,
    AcademicDepartment,
    AttendanceRecord,
    Course,
    CourseSchedule,
    ProgramOption,
    Session,
)
from accounts.models import FaceProfile


class StudentDashboardTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.student = User.objects.create_user(username='student_user', password='pass1234', role='STUDENT')
        self.lecturer = User.objects.create_user(username='lecturer_user', password='pass1234', role='LECTURER')
        self.course = Course.objects.create(code='CS102', name='Software Engineering', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)
        started = timezone.now()
        expires = started + timezone.timedelta(hours=1)
        self.session = Session.objects.create(
            course=self.course,
            lecturer=self.lecturer,
            qr_token='student-token',
            scheduled_started_at=started,
            started_at=started,
            expires_at=expires,
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            requires_sign_out=True,
            is_anchored=True,
        )
        FaceProfile.objects.create(user=self.student, descriptor=[0.0] * 128)
        AttendanceRecord.objects.create(
            student=self.student,
            session=self.session,
            course=self.course,
            device_fingerprint='fp-1',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash='abc123',
        )

    def test_student_dashboard_renders_status_cards(self):
        self.client.force_login(self.student)
        response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Student Dashboard')
        self.assertContains(response, 'Quick attendance scan')
        self.assertContains(response, 'Start scanner')
        self.assertContains(response, 'Active sessions')
        self.assertContains(response, 'Second scan enabled')
        self.assertContains(response, 'Live')
        self.assertContains(response, 'Open course details')
        self.assertContains(response, 'View sessions')
        self.assertContains(response, 'Sign out')
        self.assertContains(response, 'Recent attendance')
        self.assertContains(response, 'Partial')

    def test_student_dashboard_includes_split_history_chart_data(self):
        self.client.force_login(self.student)
        response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "label: 'Verified'")
        self.assertContains(response, "label: 'Unverified'")
        self.assertContains(response, 'studentActiveSessionsData')
        self.assertContains(response, 'attendanceScannerStartBtn')
        self.assertContains(response, 'Download PDF')

    def test_student_dashboard_finds_sessions_from_class_membership(self):
        User = get_user_model()
        class_student = User.objects.create_user(username='class_student', password='pass1234', role='STUDENT')
        department = AcademicDepartment.objects.create(code='CS', name='Computer Science')
        option = ProgramOption.objects.create(department=department, code='SE', name='Software Engineering')
        academic_class = AcademicClass.objects.create(option=option, name='Y2 SE')
        academic_class.students.add(class_student)

        class_course = Course.objects.create(code='CS220', name='Class Assigned Course', lecturer=self.lecturer)
        class_course.classes.add(academic_class)

        now = timezone.now()
        Session.objects.create(
            course=class_course,
            lecturer=self.lecturer,
            qr_token='class-active-token',
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timezone.timedelta(hours=1),
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            is_anchored=True,
        )
        Session.objects.create(
            course=class_course,
            lecturer=self.lecturer,
            qr_token='class-upcoming-token',
            scheduled_started_at=now + timezone.timedelta(hours=2),
            started_at=now + timezone.timedelta(hours=2),
            expires_at=now + timezone.timedelta(hours=3),
            is_anchored=False,
        )

        self.client.force_login(class_student)
        response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'CS220')
        self.assertContains(response, 'Class Assigned Course')
        self.assertContains(response, 'Active')
        self.assertContains(response, 'Upcoming')

        live = self.client.get('/accounts/dashboard/live/')
        self.assertEqual(live.status_code, 200)
        data = live.json()
        self.assertEqual(data['open_count'], 1)
        self.assertEqual(data['upcoming_count'], 1)

    def test_student_dashboard_finds_sessions_from_schedule_class_membership(self):
        User = get_user_model()
        class_student = User.objects.create_user(username='schedule_student', password='pass1234', role='STUDENT')
        department = AcademicDepartment.objects.create(code='IT', name='Information Technology')
        option = ProgramOption.objects.create(department=department, code='SYS', name='Systems')
        academic_class = AcademicClass.objects.create(option=option, name='IT I')
        academic_class.students.add(class_student)

        class_course = Course.objects.create(code='IT110', name='Schedule Assigned Course', lecturer=self.lecturer)
        now = timezone.now()
        CourseSchedule.objects.create(
            course=class_course,
            lecturer=self.lecturer,
            academic_class=academic_class,
            date=timezone.localdate(now),
            start_time=timezone.localtime(now).time(),
            end_time=timezone.localtime(now + timezone.timedelta(hours=1)).time(),
        )
        Session.objects.create(
            course=class_course,
            lecturer=self.lecturer,
            qr_token='schedule-class-active-token',
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timezone.timedelta(hours=1),
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            is_anchored=True,
        )

        self.client.force_login(class_student)
        response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'IT110')
        live = self.client.get('/accounts/dashboard/live/')
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.json()['open_count'], 1)

    def test_student_dashboard_hides_session_for_other_class_when_session_academic_class_is_set(self):
        User = get_user_model()
        it_student = User.objects.create_user(username='it_student', password='pass1234', role='STUDENT')
        am_student = User.objects.create_user(username='am_student', password='pass1234', role='STUDENT')

        department = AcademicDepartment.objects.create(code='ENG', name='Engineering')
        option = ProgramOption.objects.create(department=department, code='IT', name='Information Technology')
        it_class = AcademicClass.objects.create(option=option, name='IT Year 1')
        am_class = AcademicClass.objects.create(option=option, name='AM Year 1')
        it_class.students.add(it_student)
        am_class.students.add(am_student)

        class_course = Course.objects.create(code='ENG101', name='Engineering Fundamentals', lecturer=self.lecturer)
        class_course.classes.add(it_class, am_class)

        now = timezone.now()
        Session.objects.create(
            course=class_course,
            lecturer=self.lecturer,
            academic_class=it_class,
            qr_token='class-specific-token',
            scheduled_started_at=now,
            started_at=now,
            expires_at=now + timezone.timedelta(hours=1),
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
            is_anchored=True,
        )
        FaceProfile.objects.create(user=am_student, descriptor=[0.0] * 128)

        self.client.force_login(am_student)
        response = self.client.get('/accounts/dashboard/')

        self.assertEqual(response.status_code, 200)

        live = self.client.get('/accounts/dashboard/live/')
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.json()['open_count'], 0)
        self.assertEqual(live.json()['upcoming_count'], 0)
