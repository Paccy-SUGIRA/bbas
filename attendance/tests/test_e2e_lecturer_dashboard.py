from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.contrib.auth import get_user_model
from django.test import Client
try:
    from selenium import webdriver
    from selenium.common.exceptions import WebDriverException, NoAlertPresentException
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except Exception:
    import pytest
    pytest.skip('selenium not installed; skipping E2E tests', allow_module_level=True)
from attendance.models import Course, Session, AttendanceRecord
from django.utils import timezone


class LecturerDashboardE2ETest(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        try:
            options = webdriver.ChromeOptions()
            options.add_argument('--headless=new')
            options.add_argument('--no-sandbox')
            options.add_argument('--disable-dev-shm-usage')
            cls.driver = webdriver.Chrome(options=options)
            cls.driver.implicitly_wait(5)
        except WebDriverException:
            cls.driver = None

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, 'driver', None):
            cls.driver.quit()
        super().tearDownClass()

    def setUp(self):
        if not self.driver:
            self.skipTest('WebDriver not available; skipping E2E test')

        User = get_user_model()
        self.lecturer = User.objects.create_user(username='e2e_lect', password='pass', role='LECTURER')
        self.student = User.objects.create_user(username='e2e_stud', password='pass', role='STUDENT')

        self.course = Course.objects.create(code='E2E1', name='E2E Course', lecturer=self.lecturer)
        self.course.enrolled_students.add(self.student)

        started = timezone.now()
        expires = started + timezone.timedelta(minutes=30)
        self.session = Session.objects.create(course=self.course, lecturer=self.lecturer, qr_token='e2eq', scheduled_started_at=started, started_at=started, expires_at=expires, location_lat=0.0, location_lng=0.0, location_radius_metres=100, requires_sign_out=True, is_anchored=True)

        self.att = AttendanceRecord.objects.create(student=self.student, session=self.session, course=self.course, device_fingerprint='fp', location_lat=0.0, location_lng=0.0, blockchain_hash='h')

        # Use Django test client to create authenticated session and csrftoken
        self.client = Client()
        self.client.force_login(self.lecturer)
        # GET dashboard to ensure cookies are populated
        resp = self.client.get('/accounts/dashboard/')
        sessionid = self.client.cookies.get('sessionid').value
        csrftoken = self.client.cookies.get('csrftoken').value

        # Set cookies in Selenium driver
        self.driver.get(self.live_server_url + '/')
        self.driver.add_cookie({'name': 'sessionid', 'value': sessionid, 'path': '/'})
        if csrftoken:
            self.driver.add_cookie({'name': 'csrftoken', 'value': csrftoken, 'path': '/'})

    def test_sign_out_via_dashboard(self):
        # Open dashboard
        self.driver.get(self.live_server_url + '/accounts/dashboard/')

        # Wait for attendance table to load and find first sign out button
        wait = WebDriverWait(self.driver, 10)
        tbody = wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, '#attendanceTable tbody')))
        # find signout button if present
        signout_btn = None
        try:
            signout_btn = tbody.find_element(By.CSS_SELECTOR, 'button.signoutBtn')
        except Exception:
            self.fail('Sign out button not found in attendance table')

        # Click sign out and accept confirm dialog
        signout_btn.click()
        try:
            alert = wait.until(EC.alert_is_present())
            alert.accept()
        except NoAlertPresentException:
            pass

        # Wait briefly for UI refresh
        wait.until(lambda d: d.find_element(By.CSS_SELECTOR, '#attendanceTable tbody tr td:nth-child(3)').text != '-')

        # Backend check
        self.att.refresh_from_db()
        self.assertIsNotNone(self.att.signed_out_at)
