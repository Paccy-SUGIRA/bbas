DEVELOPER GUIDE
===============

Purpose
-------
This file helps a new developer understand, run, and extend the project. It documents the architecture, important code locations, developer setup, key flows (timetable → session → open → attendance), testing and migration commands, and recommended follow-ups.

Quick setup (development)
-------------------------
1. Create a Python virtualenv and activate it:

```bash
python -m venv venv
source venv/bin/activate
```

2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Create and apply migrations:

```bash
python manage.py makemigrations
python manage.py migrate
```

4. Create a superuser (for admin/dashboard use):

```bash
python manage.py createsuperuser
```

5. Run the dev server:

```bash
python manage.py runserver
```

Key environment notes
---------------------
- The codebase runs with Django session authentication for dashboards; JWTs are used only by the SPA/testing flows.
- In dev, `DEBUG=True` is acceptable; for production, ensure all security checks in `python manage.py check --deploy` are addressed.
- Set a secure `SECRET_KEY` in production and configure allowed hosts.

Project architecture (high level)
---------------------------------
- Backend: Django (views + DRF where appropriate). Templates are server-rendered for the canonical dashboards.
- Frontend: Server-side rendered templates (Bootstrap 5, Chart.js) with small client JS for interactions (e.g., hiding the weekday input, geolocation capture) and jsQR for student scanning.
- Data: Primary models in `attendance` app. UUID PKs are used.
- Background: Simple background anchoring (thread triggered on transaction.on_commit) is used for blockchain anchoring.

Core domain models & responsibilities
------------------------------------
- `CourseSchedule` (`attendance/models.py`)
  - Represents an admin-created timetable slot.
  - Fields: course FK, lecturer FK, academic_class FK, either `date` or `weekday`, `start_time`/`end_time`, optional `location_lat`/`location_lng` and `location_radius_metres`.

- `Session` (`attendance/models.py`)
  - Generated from `CourseSchedule` by the generator command.
  - Session `location_lat`/`location_lng` are nullable: lecturers supply live coordinates when they "open" a session.

Key flows (end-to-end)
----------------------
1. Admin creates `CourseSchedule` via the accounts admin dashboard UI.
2. Admin calls the generator preview or run (UI or management command) to produce `Session` instances for a date range.
   - Command: `python manage.py generate_sessions_from_timetable --from YYYY-MM-DD --to YYYY-MM-DD [--dry-run]`
   - Preview endpoint exists in `accounts/views.py` and the Admin UI calls it for a dry-run.
   - The generator is idempotent and avoids duplicating sessions.
3. At session time, the lecturer uses the dashboard/course page and clicks `Open Session`.
   - This action records the lecturer's live geolocation into the `Session` and sets the session to active.
4. Students submit attendance via scanner or form (frontend scanning with jsQR or manual submit).
   - `SubmitAttendanceView` (`attendance/views.py`) validates enrollment, device fingerprint (binds on first scan), and distance between the submitted GPS and the lecturer-supplied session GPS using a haversine check.
   - On success, attendance data is recorded and a blockchain anchoring job is queued (background thread via `transaction.on_commit`).

Where to look (key files)
-------------------------
- Models
  - `attendance/models.py` — `CourseSchedule`, `Session`, attendance records
- Generator
  - `attendance/management/commands/generate_sessions_from_timetable.py` — idempotent generator with `--dry-run`
- Views (attendance)
  - `attendance/views.py` — `OpenSessionView`, `SubmitAttendanceView`, sign-out/close views, background anchor logic
- Accounts/dashboard
  - `accounts/views.py` — `dashboard_view`, `AdminSchedulesAPI`, `admin_create_schedule`, `admin_generate_sessions_preview`, `admin_generate_sessions_run`
  - `accounts/urls.py` — admin dashboard endpoints
  - `templates/accounts/dashboard_admin.html` — admin schedules UI and generator UI
- Templates (lecturer / course view)
  - `templates/attendance/course_detail.html` — lecturer session listing and Open Session UI
- URLs
  - `attendance/urls.py`, `accounts/urls.py`
- Tests
  - `attendance/tests/` — timetable flow tests and attendance tests
  - `accounts/tests/` — admin dashboard tests
- Migrations
  - `attendance/migrations/` — look for 0004..0006 (CourseSchedule, academic_class FK, nullable session location fields)

Commands you will use frequently
--------------------------------
- Run server: `python manage.py runserver`
- Run migrations: `python manage.py migrate`
- Make migrations: `python manage.py makemigrations attendance`
- Generator dry-run: `python manage.py generate_sessions_from_timetable --from 2026-06-03 --to 2026-06-10 --dry-run`
- Run tests: `python manage.py test`
- System checks: `python manage.py check --deploy`

Testing guidance
----------------
- Tests are located under `attendance/tests/` and `accounts/tests/`.
- If tests fail due to migrations, ensure you ran `makemigrations` and `migrate` and that the test DB is in sync.
- Common test pitfalls:
  - Test discovery issues: ensure test modules are inside packages (i.e., `tests/` with `__init__.py`) not shadowing `tests.py` at app root.
  - Authentication-sensitive tests: dashboard endpoints use session auth; use Django test client with `client.login()` rather than DRF's APIClient when hitting session-auth views.

Debugging tips
--------------
- Dashboard 500s: check server log stacktrace for views returning `None` instead of `HttpResponse` (common when template/branch code was accidentally removed).
- Generator output: generator prints to stdout; the admin endpoints currently return the command stdout — inspect for parseable lines or run the management command directly to debug.
- Background anchor failures: search logs for anchor thread exceptions; add logging in `attendance/views.py` around `_background_anchor` and `transaction.on_commit`.

Overlap & validation rules
--------------------------
- `admin_create_schedule` enforces no overlapping schedules for the same lecturer or the same course within the same date/weekday/time range. See overlap validation in `accounts/views.py`.

Security notes
--------------
- Production must set `SECRET_KEY` and configure `ALLOWED_HOSTS`, HTTPS, HSTS, and other `check --deploy` requirements.
- Attendance submission enforces device fingerprint binding and CSRF for session-auth endpoints.

Recommended follow-ups (prioritized)
------------------------------------
1. UX: make the lecturer selector searchable and add multi-select class assignment in the admin schedule UI.
2. Improve generator preview output to return structured JSON (so the UI can present a clear list of created/skipped sessions).
3. Add unit tests for overlap boundary conditions and timezone edge cases.
4. Improve logging/monitoring around background anchoring and generator runs.
5. Add a short CONTRIBUTING.md describing how to add changelogs, tests, and run the generator locally.

Files touched during recent work (fast reference)
------------------------------------------------
- `attendance/models.py` — added `CourseSchedule`, made `Session.location_*` nullable
- `attendance/management/commands/generate_sessions_from_timetable.py` — generator
- `attendance/views.py` — `OpenSessionView`, `SubmitAttendanceView` enhancements and background anchor integration
- `accounts/views.py` — admin schedule API, creation endpoint, generate preview/run endpoints
- `templates/accounts/dashboard_admin.html` — schedules UI + generator UI
- `templates/attendance/course_detail.html` — lecturer open session UI
- Tests: `attendance/tests/test_timetable_session_flow.py`, other attendance and accounts tests updated

Contact / handoff
-----------------
- If you take over, start by running the dev server and reproducing the admin workflow: create a `CourseSchedule` → generator dry-run → run → lecturer open → student submit. The minimal set of files to inspect first are `attendance/models.py`, `attendance/views.py`, and `attendance/management/commands/generate_sessions_from_timetable.py`.

If you'd like, I can now:
- add `Provide test & migration guide` details into this repo as a separate `TESTING.md`, or
- create a `CONTRIBUTING.md` and `CHANGELOG.md` skeleton, or
- implement the generator JSON-preview endpoint for richer UI feedback.

---
Generated on: 2026-06-04
