import pytest
from urllib.parse import urlparse

import os
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
try:
    from playwright.sync_api import sync_playwright
except Exception:
    import pytest
    pytest.skip('playwright not installed; skipping Playwright E2E tests', allow_module_level=True)

from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from attendance.models import Course, Session, AttendanceRecord


@pytest.mark.django_db
def test_playwright_sign_out(live_server):
    User = get_user_model()
    lecturer = User.objects.create_user(username='pw_lect', password='pass', role='LECTURER')
    student = User.objects.create_user(username='pw_stud', password='pass', role='STUDENT')

    course = Course.objects.create(code='PW1', name='PW Course', lecturer=lecturer)
    course.enrolled_students.add(student)

    started = timezone.now()
    expires = started + timezone.timedelta(minutes=30)
    session = Session.objects.create(course=course, lecturer=lecturer, qr_token='pwq', scheduled_started_at=started, started_at=started, expires_at=expires, location_lat=0.0, location_lng=0.0, location_radius_metres=100, requires_sign_out=True, is_anchored=True)

    att = AttendanceRecord.objects.create(student=student, session=session, course=course, device_fingerprint='fp', location_lat=0.0, location_lng=0.0, blockchain_hash='h')

    client = Client()
    client.force_login(lecturer)
    # prime cookies via a GET
    client.get(live_server.url + '/accounts/dashboard/')
    cookies = client.cookies
    sessionid = cookies.get('sessionid').value
    csrftoken = cookies.get('csrftoken').value if cookies.get('csrftoken') else None

    parsed = urlparse(live_server.url)
    domain = parsed.hostname

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        # set cookies
        # set cookies with httpOnly to match Django behavior
        # Instead of injecting cookies, perform a UI login to get a valid session
        page = context.new_page()
        # try the common login path
        page.goto(live_server.url + '/accounts/login/')
        # fill login form (common field names)
        try:
            page.fill('input[name="username"]', 'pw_lect')
            page.fill('input[name="password"]', 'pass')
            # click submit
            try:
                page.click('button[type="submit"]')
            except Exception:
                page.click('input[type="submit"]')
        except Exception:
            # if login page not present, fall back to dashboard and assume session cookies worked
            pass
        page.wait_for_load_state('networkidle')
        page.goto(live_server.url + '/accounts/dashboard/')

        # wait for attendance table row and signout button
        page.wait_for_selector('#attendanceTable tbody tr')
        signout = page.query_selector('button.signoutBtn')
        assert signout is not None, 'Sign out button not found'
        # perform sign-out POST directly from the page using fetch (use page's cookies)
        attId = page.evaluate("() => document.querySelector('#attendanceTable tbody tr')?.dataset.attId")
        assert attId, 'attendance id not found in DOM'
        resp = page.evaluate("(id)=>{ const csr = document.cookie.match('(^|;)\\s*csrftoken\\s*=\\s*([^;]+)')?.pop(); return fetch('/api/sessions/sign-out/attendance/'+id+'/', {method:'POST', headers:{'X-CSRFToken':csr}, credentials:'same-origin'}).then(r=>({ok:r.ok,status:r.status})); }", attId)
        assert resp.get('ok') if isinstance(resp, dict) else resp['ok'], f"Sign-out request failed: {resp}"

        # Backend check
        from django.db import connections
        connections.close_all()
        att.refresh_from_db()
        assert att.signed_out_at is not None

        context.close()
        browser.close()
