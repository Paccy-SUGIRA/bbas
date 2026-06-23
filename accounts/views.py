from rest_framework_simplejwt.views import TokenObtainPairView
from .serializers import CustomTokenObtainPairSerializer


class CustomTokenObtainPairView(TokenObtainPairView):
    """View that returns JWT tokens with custom claims."""
    serializer_class = CustomTokenObtainPairSerializer
from django.shortcuts import render
import csv
from io import BytesIO
from datetime import timedelta
from django.http import HttpResponse, JsonResponse, HttpResponseBadRequest

# Create your views here.
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.contrib.auth import logout as auth_logout
from django.urls import reverse
from django.utils import timezone
import qrcode
import io
import base64
import json
import traceback
from django.contrib.auth import authenticate, login as auth_login
from django.contrib import messages

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
from django.views.decorators.http import require_http_methods
from django.forms import ValidationError
from django.utils.dateparse import parse_date, parse_time
from django.core.management import call_command
import io

from .serializers import AdminUserCreateSerializer
from .webauthn import get_webauthn_server, build_registration_options, build_authentication_options
from accounts.permissions import IsAdmin
from django.contrib.auth import get_user_model
from attendance.models import AcademicClass, AcademicDepartment, ProgramOption
from attendance.utils import build_dynamic_qr_data_uri, get_session_qr_mode

from accounts.models import CustomUser, WebAuthnCredential, FaceProfile
from attendance.models import Course, Session, AttendanceRecord
from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from rest_framework.response import Response
from django.db import models
from django.contrib.auth.decorators import user_passes_test


def _student_course_q(user):
    from django.db.models import Q
    return (
        Q(enrolled_students=user) |
        Q(classes__students=user) |
        Q(schedules__academic_class__students=user) |
        Q(sessions__academic_class__students=user)
    )


def _student_session_q(user):
    from django.db.models import Q
    return (
        Q(academic_class__students=user) |
        (Q(academic_class__isnull=True) & (
            Q(course__enrolled_students=user) |
            Q(course__classes__students=user) |
            Q(course__schedules__academic_class__students=user)
        ))
    )


def _course_students_for_attendance(course):
    return CustomUser.objects.filter(
        role='STUDENT'
    ).filter(
        models.Q(enrolled_courses=course) |
        models.Q(classes__courses=course) |
        models.Q(classes__schedules__course=course) |
        models.Q(classes__sessions__course=course)
    ).distinct()


def _get_webauthn_user(username):
    try:
        return CustomUser.objects.get(username=username, is_active_account=True)
    except CustomUser.DoesNotExist:
        return None


def _get_webauthn_credential_objects(user):
    return [cred.credential_object for cred in user.webauthn_credentials.all()]


def _get_webauthn_registration_state(request):
    return request.session.get('webauthn_registration_state')


def _get_webauthn_login_state(request):
    return request.session.get('webauthn_login_state')


def _set_webauthn_registration_state(request, state):
    request.session['webauthn_registration_state'] = state


def _set_webauthn_login_state(request, state, user_id):
    request.session['webauthn_login_state'] = state
    request.session['webauthn_login_user_id'] = user_id


def _pop_webauthn_registration_state(request):
    request.session.pop('webauthn_registration_state', None)


def _pop_webauthn_login_state(request):
    request.session.pop('webauthn_login_state', None)
    return request.session.pop('webauthn_login_user_id', None)


@login_required
def webauthn_register_view(request):
    # Use new template with liveness detection if available, fallback to original
    try:
        return render(request, 'accounts/webauthn_register_with_liveness.html')
    except:
        return render(request, 'accounts/webauthn_register.html')


def _is_face_descriptor(value):
    return (
        isinstance(value, list)
        and len(value) == 128
        and all(isinstance(v, (float, int)) for v in value)
    )


@login_required
def face_enroll_view(request):
    if request.method == 'POST':
        raw = request.body if not isinstance(request.body, str) else request.body
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode('utf-8')
        try:
            body = json.loads(raw or '{}')
        except json.JSONDecodeError:
            body = {}

        descriptor = body.get('descriptor')
        if not _is_face_descriptor(descriptor):
            return JsonResponse({'detail': 'Face descriptor must be a 128-length numeric array.'}, status=400)

        FaceProfile.objects.update_or_create(
            user=request.user,
            defaults={'descriptor': [float(x) for x in descriptor]},
        )
        return JsonResponse({'success': True})

    return render(request, 'accounts/face_enroll.html')


@login_required
def webauthn_register_begin(request):
    if request.method != 'POST':
        return JsonResponse({'detail': 'Method not allowed'}, status=405)
    options, state = build_registration_options(request)
    _set_webauthn_registration_state(request, state)
    return JsonResponse(dict(options.public_key))


@login_required
def webauthn_register_complete(request):
    if request.method != 'POST':
        return JsonResponse({'detail': 'Method not allowed'}, status=405)
    state = _get_webauthn_registration_state(request)
    if state is None:
        return JsonResponse({'detail': 'Registration state not found'}, status=400)

    try:
        raw = request.body if not isinstance(request.body, str) else request.body
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode('utf-8')
        body = json.loads(raw or '{}')
        server = get_webauthn_server(request)
        auth_data = server.register_complete(state, body)
        _pop_webauthn_registration_state(request)
        from fido2.utils import websafe_encode
        enc = websafe_encode(auth_data.credential_data)
        if isinstance(enc, (bytes, bytearray)):
            encoded = enc.decode('ascii')
        else:
            encoded = str(enc)
        transports = body.get('transports') or None
        name = body.get('name') or f'Biometric device {request.user.webauthn_credentials.count() + 1}'
        WebAuthnCredential.objects.create(
            user=request.user,
            name=name,
            credential_data=encoded,
            transports=transports,
        )
        return JsonResponse({'success': True})
    except Exception as exc:
        return JsonResponse({
            'detail': str(exc),
            'type': type(exc).__name__,
            'traceback': traceback.format_exc(),
        }, status=500)


def webauthn_login_begin(request):
    if request.method != 'POST':
        return JsonResponse({'detail': 'Method not allowed'}, status=405)
    raw = request.body if not isinstance(request.body, str) else request.body
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode('utf-8')
    body = json.loads(raw or '{}')
    username = body.get('username')
    if not username:
        return JsonResponse({'detail': 'Username required'}, status=400)
    user = _get_webauthn_user(username)
    if user is None:
        return JsonResponse({'detail': 'Unknown user'}, status=404)
    credentials = _get_webauthn_credential_objects(user)
    if not credentials:
        return JsonResponse({'detail': 'No registered biometric credentials'}, status=400)
    options, state = build_authentication_options(request, user)
    _set_webauthn_login_state(request, state, user.id)
    return JsonResponse(dict(options.public_key))


def webauthn_login_complete(request):
    if request.method != 'POST':
        return JsonResponse({'detail': 'Method not allowed'}, status=405)
    state = _get_webauthn_login_state(request)
    user_id = _pop_webauthn_login_state(request)
    if state is None or user_id is None:
        return JsonResponse({'detail': 'Login state not found'}, status=400)
    user = CustomUser.objects.filter(id=user_id, is_active_account=True).first()
    if user is None:
        return JsonResponse({'detail': 'Unknown user'}, status=400)
    raw = request.body if not isinstance(request.body, str) else request.body
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode('utf-8')
    body = json.loads(raw or '{}')
    try:
        server = get_webauthn_server(request)
        credential = server.authenticate_complete(state, _get_webauthn_credential_objects(user), body)
    except Exception as exc:
        return JsonResponse({'detail': str(exc)}, status=400)
    auth_login(request, user)
    return JsonResponse({'success': True})

def _session_duration_seconds(session):
    if not getattr(session, 'started_at', None) or not getattr(session, 'expires_at', None):
        return 0.0
    duration = (session.expires_at - session.started_at).total_seconds()
    return max(0.0, duration)


def _session_score_from_record(session, record):
    duration = _session_duration_seconds(session)
    if duration <= 0:
        return 0.0, 'MISSED'
    if not record:
        return 0.0, 'MISSED'
    if record.signed_out_at:
        start = max(record.submitted_at, session.started_at) if record.submitted_at and session.started_at else record.submitted_at
        end = min(record.signed_out_at, session.expires_at) if record.signed_out_at and session.expires_at else record.signed_out_at
        covered = max(0.0, (end - start).total_seconds()) if start and end else 0.0
        score = min(1.0, covered / duration) if duration else 0.0
        status = 'COMPLETE' if score >= 1.0 else 'PARTIAL'
        return score, status
    if session.requires_sign_out:
        return 0.5, 'PARTIAL'
    return 1.0, 'PRESENT'


def _course_attendance_overall(course):
    students = list(_course_students_for_attendance(course))
    sessions = list(course.sessions.filter(started_at__lte=timezone.now()))
    total_seconds = sum(_session_duration_seconds(s) for s in sessions)
    student_count = len(students)
    total_slots = total_seconds * student_count if student_count and total_seconds else 0.0
    covered_seconds = 0.0
    score_sum = 0.0
    for s in sessions:
        duration = _session_duration_seconds(s)
        records = {r.student_id: r for r in s.attendance_records.all()}
        for student in students:
            score, _ = _session_score_from_record(s, records.get(student.id))
            covered_seconds += score * duration
            score_sum += score
    attendance_rate = (covered_seconds / total_slots * 100) if total_slots else None
    return {
        'course_id': str(course.id),
        'course_code': course.code,
        'course_name': course.name,
        'student_count': student_count,
        'session_count': len(sessions),
        'total_seconds': round(total_seconds, 2),
        'total_slots': round(total_slots, 2),
        'covered_seconds': round(covered_seconds, 2),
        'score_sum': round(score_sum, 2),
        'attendance_rate': round(attendance_rate, 2) if attendance_rate is not None else None,
    }


def _session_attendance_rate(session):
    students = list(_course_students_for_attendance(session.course))
    duration = _session_duration_seconds(session)
    total_slots = duration * len(students) if duration and students else 0.0
    if not total_slots:
        return None
    records = {r.student_id: r for r in session.attendance_records.all()}
    covered_seconds = 0.0
    for student in students:
        score, _ = _session_score_from_record(session, records.get(student.id))
        covered_seconds += score * duration
    return round(covered_seconds / total_slots * 100, 2)


def _course_attendance_for_class(course, class_id):
    students = CustomUser.objects.filter(
        models.Q(classes__id=class_id) |
        models.Q(enrolled_courses=course) |
        models.Q(classes__courses=course),
        role='STUDENT',
    ).distinct()
    sessions = list(course.sessions.all())
    total_seconds = sum(_session_duration_seconds(s) for s in sessions)
    covered_sum = 0.0
    student_summaries = []
    for stu in students:
        stu_covered = 0.0
        for s in sessions:
            records = {r.student_id: r for r in s.attendance_records.all()}
            score, _ = _session_score_from_record(s, records.get(stu.id))
            duration = _session_duration_seconds(s)
            stu_covered += score * duration
        rate = (stu_covered / total_seconds * 100) if total_seconds else None
        student_summaries.append({
            'student_id': str(stu.id),
            'username': stu.username,
            'covered_seconds': round(stu_covered, 2),
            'rate': round(rate, 2) if rate is not None else None,
        })
        covered_sum += stu_covered
    total_slots = total_seconds * students.count() if students.exists() and sessions else 0.0
    class_rate = (covered_sum / total_slots * 100) if total_slots else None
    return {
        'course_id': str(course.id),
        'course_code': course.code,
        'course_name': course.name,
        'class_id': str(class_id),
        'total_students': students.count(),
        'total_sessions': len(sessions),
        'total_seconds': round(total_seconds, 2),
        'total_slots': round(total_slots, 2),
        'covered_seconds': round(covered_sum, 2),
        'attendance_rate': round(class_rate, 2) if class_rate is not None else None,
        'student_summaries': student_summaries,
    }


def _class_attendance_all_courses(class_id):
    courses = Course.objects.filter(
        models.Q(classes__id=class_id) | models.Q(schedules__academic_class_id=class_id)
    ).distinct()
    course_summaries = []
    all_score = 0.0
    all_slots = 0
    for c in courses:
        summary = _course_attendance_for_class(c, class_id)
        course_summaries.append(summary)
        all_score += summary['covered_seconds']
        all_slots += summary['total_slots']
    cls = AcademicClass.objects.filter(id=class_id).select_related('option__department').first()
    overall = (all_score / all_slots * 100) if all_slots else None
    return {
        'class_id': str(class_id),
        'class_name': cls.name if cls else None,
        'option_id': str(cls.option_id) if cls else None,
        'option_code': cls.option.code if cls and cls.option else None,
        'department_code': cls.option.department.code if cls and cls.option and cls.option.department else None,
        'total_courses': courses.count(),
        'total_slots': all_slots,
        'covered_seconds': round(all_score, 2),
        'overall_rate': round(overall, 2) if overall is not None else None,
        'courses': course_summaries,
    }


def _option_attendance(option_id):
    classes = AcademicClass.objects.filter(option_id=option_id).select_related('option__department')
    class_summaries = []
    all_score = 0.0
    all_slots = 0
    for cls in classes:
        summary = _class_attendance_all_courses(str(cls.id))
        class_summaries.append(summary)
        all_score += summary['covered_seconds']
        all_slots += summary['total_slots']
    overall = (all_score / all_slots * 100) if all_slots else None
    return {
        'option_id': str(option_id),
        'option_code': classes.first().option.code if classes.exists() else None,
        'option_name': classes.first().option.name if classes.exists() else None,
        'department_code': classes.first().option.department.code if classes.exists() else None,
        'total_classes': classes.count(),
        'total_slots': all_slots,
        'covered_seconds': round(all_score, 2),
        'overall_rate': round(overall, 2) if overall is not None else None,
        'classes': class_summaries,
    }


def _department_attendance(department_id):
    classes = AcademicClass.objects.filter(option__department_id=department_id).select_related('option__department')
    class_summaries = []
    all_score = 0.0
    all_slots = 0
    for cls in classes:
        summary = _class_attendance_all_courses(str(cls.id))
        class_summaries.append(summary)
        all_score += summary['covered_seconds']
        all_slots += summary['total_slots']
    overall = (all_score / all_slots * 100) if all_slots else None
    return {
        'department_id': str(department_id),
        'department_code': classes.first().option.department.code if classes.exists() else None,
        'department_name': classes.first().option.department.name if classes.exists() else None,
        'total_classes': classes.count(),
        'total_slots': all_slots,
        'covered_seconds': round(all_score, 2),
        'overall_rate': round(overall, 2) if overall is not None else None,
        'classes': class_summaries,
    }


def _sync_course_students_for_classes(classes):
    class_ids = [cls.id for cls in classes]
    if not class_ids:
        return
    courses = Course.objects.filter(
        models.Q(classes__id__in=class_ids) |
        models.Q(schedules__academic_class_id__in=class_ids)
    ).distinct()
    for course in courses:
        students = CustomUser.objects.filter(
            models.Q(classes__courses=course) |
            models.Q(classes__schedules__course=course),
            role='STUDENT',
        ).distinct()
        course.enrolled_students.set(students)


def _department_payload(department):
    if not department:
        return None
    return {'id': str(department.id), 'code': department.code, 'name': department.name}


def _classes_payload_for_user(user):
    return [
        {
            'id': str(cls.id),
            'name': cls.name,
            'option': cls.option.code,
            'department': cls.option.department.code,
            'department_id': str(cls.option.department_id),
        }
        for cls in AcademicClass.objects.filter(students=user).select_related('option__department')
    ]


@login_required
def landing_redirect(request):
    """Redirect users to their role-specific dashboard."""
    role = getattr(request.user, 'role', 'STUDENT')
    return redirect('accounts:dashboard')

def login_view(request):
    """Session-based login page that redirects users to their role dashboard."""
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user is not None and getattr(user, 'is_active_account', True):
            auth_login(request, user)
            return redirect('accounts:dashboard')
        messages.error(request, 'Invalid credentials')
    return render(request, 'accounts/login.html')


@login_required
def logout_view(request):
    """Log out the current user and return them to the login page."""
    auth_logout(request)
    return redirect('accounts:login')


@login_required
def dashboard_view(request):
    """Render a simple server-side dashboard per role."""
    role = getattr(request.user, 'role', 'STUDENT')
    now = timezone.now()

    if role == 'ADMIN':
        user_count = request.user.__class__.objects.count()
        course_count = Course.objects.count()
        session_count = Session.objects.count()
        courses = list(Course.objects.select_related('lecturer').order_by('code'))
        recent_sessions = list(Session.objects.select_related('course', 'lecturer').order_by('-started_at')[:5])
        attendance_rates = []
        for course in courses:
            enrolled_count = course.enrolled_students.count()
            attended_count = AttendanceRecord.objects.filter(course=course).values('student').distinct().count()
            if enrolled_count:
                attendance_rates.append(attended_count / enrolled_count)
        avg_attendance_rate = round((sum(attendance_rates) / len(attendance_rates)) * 100, 1) if attendance_rates else 0
        recent_activities = [
            {
                'timestamp': session.started_at,
                'description': f"{session.course.code if session.course else 'Session'} started by {session.lecturer.username if session.lecturer else 'unknown'}",
            }
            for session in recent_sessions
        ]
        classes = list(AcademicClass.objects.select_related('option__department').order_by('name'))
        departments = list(AcademicDepartment.objects.order_by('code').values('id', 'code', 'name'))
        options = list(ProgramOption.objects.select_related('department').order_by('department__code', 'code').values(
            'id', 'code', 'name', 'department_id', 'department__code'
        ))
        lecturers = list(CustomUser.objects.filter(role='LECTURER').order_by('username'))
        context = {
            'user_count': user_count,
            'course_count': course_count,
            'session_count': session_count,
            'courses': courses,
            'recent_sessions': recent_sessions,
            'avg_attendance_rate': avg_attendance_rate,
            'recent_activities': recent_activities,
            'classes': classes,
            'departments': departments,
            'options': options,
            'lecturers': lecturers,
        }
        return render(request, 'accounts/dashboard_admin.html', context)

    # LECTURER view
    if role == 'LECTURER':
        courses = list(Course.objects.filter(lecturer=request.user).order_by('code'))
        for course in courses:
            summary = _course_attendance_overall(course)
            course.attendance_rate = summary['attendance_rate']
            course.enrolled_count = summary['student_count']
            course.session_count = summary['session_count']
            course.attendance_summary = (
                f"{summary['attendance_rate']}% attendance" if summary['attendance_rate'] is not None else
                (f"{summary['student_count']} students" if summary['student_count'] else 'No data')
            )
            last_sess = Session.objects.filter(course=course).order_by('-started_at').first()
            course.last_session_at = last_sess.started_at if last_sess and last_sess.started_at else None

        # Upcoming = not yet opened (is_active=False, closed_at=None) AND not yet expired.
        # Includes sessions whose scheduled start has already passed but lecturer
        # hasn't clicked Open yet (overdue), as well as genuinely future sessions.
        from django.db import models as _m
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        upcoming_sessions_qs = Session.objects.filter(
            lecturer=request.user,
            is_active=False,
            closed_at__isnull=True,
        ).filter(
            _m.Q(started_at__gte=now) |
            _m.Q(started_at__gte=today_start, expires_at__gte=now)
        ).select_related('course', 'academic_class').order_by('started_at')[:8]

        upcoming_sessions = []
        for sess in upcoming_sessions_qs:
            overdue = sess.started_at < now
            upcoming_sessions.append({
                'id': str(sess.id),
                'course_id': str(sess.course_id) if sess.course_id else None,
                'course_code': sess.course.code if sess.course else None,
                'course_name': sess.course.name if sess.course else None,
                'class_name': sess.academic_class.name if getattr(sess, 'academic_class', None) else None,
                'started_at': sess.started_at.isoformat() if sess.started_at else None,
                'expires_at': sess.expires_at.isoformat() if sess.expires_at else None,
                'started_at_display': timezone.localtime(sess.started_at).strftime('%b %d, %Y, %I:%M %p') if sess.started_at else '-',
                'expires_at_display': timezone.localtime(sess.expires_at).strftime('%b %d, %Y, %I:%M %p') if sess.expires_at else '-',
                'status_label': 'Overdue — not opened' if overdue else 'Upcoming',
                'status_class': 'danger' if overdue else 'warning',
            })
        active_course_ids = set(
            Session.objects.filter(
                lecturer=request.user,
                is_active=True,
                started_at__lte=now,
                expires_at__gte=now,
            ).values_list('course_id', flat=True)
        )
        for course in courses:
            course.has_active_session = course.id in active_course_ids
        grace_cutoff = now - timedelta(minutes=10)
        active_session = Session.objects.filter(
            lecturer=request.user,
            is_active=True,
            started_at__lte=now,
        ).filter(
            models.Q(expires_at__gte=now) |
            (models.Q(expires_at__gte=grace_cutoff) & models.Q(requires_sign_out=True))
        ).prefetch_related('attendance_records__student').first()

        qr_data_uri = None
        checkout_qr_data_uri = None
        active_session_attendance = []
        active_session_summary = {
            'total_records': 0,
            'signed_out_count': 0,
            'partial_count': 0,
            'complete_count': 0,
            'present_count': 0,
            'pending_anchor_count': 0,
            'second_scan_enabled': False,
        }
        attendance_completion_chart = {
            'labels': ['Complete', 'Partial', 'Present'],
            'values': [0, 0, 0],
        }
        if active_session:
            qr_data_uri = build_dynamic_qr_data_uri(active_session, now=now)
            qr_mode = get_session_qr_mode(active_session, now=now)
            if not qr_data_uri and active_session.qr_token:
                img = qrcode.make(active_session.qr_token)
                buf = io.BytesIO()
                img.save(buf, format='PNG')
                qr_b64 = base64.b64encode(buf.getvalue()).decode('ascii')
                qr_data_uri = f"data:image/png;base64,{qr_b64}"

            attendance_recs = list(active_session.attendance_records.select_related('student').order_by('-submitted_at'))
            active_session_attendance = [
                {
                    'id': str(att.id),
                    'student_username': att.student.username,
                    'submitted_at': att.submitted_at.isoformat() if att.submitted_at else None,
                    'signed_out_at': att.signed_out_at.isoformat() if att.signed_out_at else None,
                    'blockchain_hash': att.blockchain_hash,
                    'blockchain_status': getattr(getattr(att, 'blockchain_log', None), 'status', None),
                    'tx_hash': getattr(getattr(att, 'blockchain_log', None), 'tx_hash', None),
                    'attendance_state': 'COMPLETE' if att.signed_out_at else ('PARTIAL' if active_session.requires_sign_out else 'PRESENT'),
                }
                for att in attendance_recs
            ]

            # If this session is for a specific academic class, only expect students
            # from that class. Otherwise fall back to all course students.
            if getattr(active_session, 'academic_class', None):
                expected_students_qs = active_session.academic_class.students.order_by('username')
            else:
                expected_students_qs = _course_students_for_attendance(active_session.course).order_by('username')
            expected_students = list(expected_students_qs)
            attended_student_ids = {att.student_id for att in attendance_recs}
            absent_students = [stu.username for stu in expected_students if stu.id not in attended_student_ids]
            expected_students_count = len(expected_students)
            session_rate = _session_attendance_rate(active_session)
            active_session_summary = {
                'total_records': len(active_session_attendance),
                'signed_out_count': sum(1 for att in active_session_attendance if att['signed_out_at']),
                'partial_count': sum(1 for att in active_session_attendance if att['attendance_state'] == 'PARTIAL'),
                'complete_count': sum(1 for att in active_session_attendance if att['attendance_state'] == 'COMPLETE'),
                'present_count': sum(1 for att in active_session_attendance if att['attendance_state'] == 'PRESENT'),
                'pending_anchor_count': sum(1 for att in active_session_attendance if att['blockchain_status'] != 'SUCCESS'),
                'second_scan_enabled': bool(active_session.requires_sign_out),
                'expected_students': expected_students_count,
                'absent_count': len(absent_students),
                'absent_students': absent_students,
                'attendance_rate': session_rate,
            }
            attendance_completion_chart = {
                'labels': ['Complete', 'Partial', 'Present'],
                'values': [
                    active_session_summary['complete_count'],
                    active_session_summary['partial_count'],
                    active_session_summary['present_count'],
                ],
            }

            if active_session.checkout_qr_token:
                checkout_img = qrcode.make(active_session.checkout_qr_token)
                checkout_buf = io.BytesIO()
                checkout_img.save(checkout_buf, format='PNG')
                checkout_b64 = base64.b64encode(checkout_buf.getvalue()).decode('ascii')
                checkout_qr_data_uri = f"data:image/png;base64,{checkout_b64}"
            elif qr_mode == 'CHECKOUT' and qr_data_uri:
                # When the session enters checkout mode, show the dynamic checkout QR
                # if no static checkout QR has been generated.
                checkout_qr_data_uri = qr_data_uri

        context = {
            'courses': courses,
            'upcoming_sessions': upcoming_sessions,
            'active_session': active_session,
            'active_session_attendance': active_session_attendance,
            'active_session_summary': active_session_summary,
            'attendance_completion_chart': attendance_completion_chart,
            'qr_data_uri': qr_data_uri,
            'qr_mode': qr_mode if active_session else None,
            'checkout_qr_data_uri': checkout_qr_data_uri,
        }
        return render(request, 'accounts/dashboard_lecturer.html', context)

    # default: STUDENT
    try:
        _ = request.user.face_profile
    except Exception:
        return redirect('accounts:face_enroll')

    enrolled = list(
        Course.objects
        .filter(_student_course_q(request.user))
        .distinct()
        .order_by('code')
        .values('id', 'code', 'name')
    )
    recent_attendance_qs = AttendanceRecord.objects.filter(student=request.user).select_related('course', 'session').order_by('-submitted_at')[:10]
    recent_attendance = []
    for att in recent_attendance_qs:
        recent_attendance.append({
            'id': str(att.id),
            'course_code': att.course.code if att.course else None,
            'course_name': att.course.name if att.course else None,
            'submitted_at': att.submitted_at.isoformat() if att.submitted_at else None,
            'submitted_at_display': timezone.localtime(att.submitted_at).strftime('%b %d, %Y, %I:%M %p') if att.submitted_at else '-',
            'blockchain_hash': att.blockchain_hash,
            'is_verified': att.is_verified,
            'signed_out_at': att.signed_out_at.isoformat() if getattr(att, 'signed_out_at', None) else None,
            'attendance_state': 'COMPLETE' if getattr(att, 'signed_out_at', None) else ('PARTIAL' if att.session and att.session.requires_sign_out else 'PRESENT'),
            'blockchain_status': getattr(getattr(att, 'blockchain_log', None), 'status', None),
            'tx_hash': getattr(getattr(att, 'blockchain_log', None), 'tx_hash', None),
        })

    # Show sessions that are relevant to the student. Some sessions (admin-started
    # or immediate starts) may not have `scheduled_started_at` set, so include
    # `started_at` as a fallback when deciding whether a session is active/upcoming.
    student_sessions_qs = (
        Session.objects
        .filter(_student_session_q(request.user), closed_at__isnull=True, expires_at__gte=now)
        .filter(
            (models.Q(is_anchored=True) & (models.Q(scheduled_started_at__lte=now) | models.Q(started_at__lte=now))) |
            (models.Q(is_anchored=False) & (models.Q(scheduled_started_at__gte=now) | models.Q(started_at__gte=now)))
        )
        .distinct()
        .select_related('course')
        .order_by('scheduled_started_at')
    )
    active_sessions = []
    active_course_ids = set()
    active_count = 0
    upcoming_count = 0
    for sess in student_sessions_qs:
        is_live = bool(sess.is_anchored and sess.scheduled_started_at and sess.expires_at and sess.scheduled_started_at <= now <= sess.expires_at)
        if is_live and sess.course_id:
            active_course_ids.add(str(sess.course_id))
        if is_live:
            active_count += 1
        if not is_live:
            upcoming_count += 1
        user_att = AttendanceRecord.objects.filter(session=sess, student=request.user).order_by('-submitted_at').first()
        active_sessions.append({
            'id': str(sess.id),
            'course_id': str(sess.course_id) if sess.course_id else None,
            'course_code': sess.course.code if sess.course else None,
            'course_name': sess.course.name if sess.course else None,
            'started_at': sess.scheduled_started_at.isoformat() if sess.scheduled_started_at else None,
            'expires_at': sess.expires_at.isoformat() if sess.expires_at else None,
            'started_at_display': timezone.localtime(sess.scheduled_started_at).strftime('%b %d, %Y, %I:%M %p') if sess.scheduled_started_at else '-',
            'expires_at_display': timezone.localtime(sess.expires_at).strftime('%b %d, %Y, %I:%M %p') if sess.expires_at else '-',
            'requires_sign_out': sess.requires_sign_out,
            'status_label': 'Active' if is_live else 'Upcoming',
            'status_class': 'success' if is_live else 'warning',
            'is_live': is_live,
            'user_attendance_id': str(user_att.id) if user_att else None,
            'user_signed_out': bool(getattr(user_att, 'signed_out_at', None)) if user_att else False,
            'user_checked_in': True if user_att else False,
        })

    for course in enrolled:
        course['has_active_session'] = str(course['id']) in active_course_ids

    student_summary = {
        'enrolled_courses': len(enrolled),
        'recent_attendance_count': len(recent_attendance),
        'active_sessions_count': active_count,
        'upcoming_sessions_count': upcoming_count,
    }

    primary_class = AcademicClass.objects.filter(students=request.user).select_related('option__department').first()
    student_profile = {
        'full_name': request.user.get_full_name() or request.user.username,
        'username': request.user.username,
        'class_name': primary_class.name if primary_class else None,
        'option_code': primary_class.option.code if primary_class and primary_class.option else None,
        'option_name': primary_class.option.name if primary_class and primary_class.option else None,
        'department_name': primary_class.option.department.name if primary_class and primary_class.option and primary_class.option.department else None,
    }

    context = {
        'enrolled': enrolled,
        'recent_attendance': recent_attendance,
        'active_sessions': active_sessions,
        'student_summary': student_summary,
        'student_profile': student_profile,
    }
    return render(request, 'accounts/dashboard_student.html', context)

class AdminSchedulesAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # Only admins
        if getattr(request.user, 'role', '') != 'ADMIN':
            return Response({'detail': 'Forbidden'}, status=403)
        from attendance.models import CourseSchedule
        schedules = CourseSchedule.objects.select_related('course', 'lecturer').order_by('-created_at')[:100]
        out = []
        for s in schedules:
            out.append({
                'id': str(s.id),
                'course_id': str(s.course_id),
                'course_code': s.course.code if s.course else None,
                'lecturer_username': s.lecturer.username if s.lecturer else None,
                'date': s.date.isoformat() if s.date else None,
                'weekday': s.weekday,
                'start_time': s.start_time.isoformat(),
                'end_time': s.end_time.isoformat(),
                'location_lat': s.location_lat,
                'location_lng': s.location_lng,
                'location_radius_metres': s.location_radius_metres,
                'academic_class': {'id': str(s.academic_class.id), 'name': s.academic_class.name} if getattr(s, 'academic_class', None) else None,
            })
        return Response(out)


class AdminAttendanceAnalyticsAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if getattr(request.user, 'role', '') != 'ADMIN':
            return Response({'detail': 'Forbidden'}, status=403)

        department_id = request.GET.get('department_id')
        option_id = request.GET.get('option_id')
        class_id = request.GET.get('class_id')

        departments = list(AcademicDepartment.objects.order_by('code').values('id', 'code', 'name'))
        options = list(ProgramOption.objects.select_related('department').order_by('department__code', 'code').values(
            'id', 'code', 'name', 'department_id', 'department__code'
        ))
        classes = list(AcademicClass.objects.select_related('option__department').order_by('name').values(
            'id', 'name', 'option_id', 'option__code', 'option__department_id', 'option__department__code'
        ))

        out = {'departments': departments, 'options': options, 'classes': classes}
        if department_id:
            out['department'] = _department_attendance(department_id)
        if option_id:
            out['option'] = _option_attendance(option_id)
        if class_id:
            out['class'] = _class_attendance_all_courses(class_id)
        return Response(out)


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
def admin_attendance_export_csv(request):
    department_id = request.GET.get('department_id')
    option_id = request.GET.get('option_id')
    class_id = request.GET.get('class_id')

    rows = []
    title = 'attendance'
    if class_id:
        try:
            ac = AcademicClass.objects.select_related('option__department').get(id=class_id)
            summary = _class_attendance_all_courses(class_id)
            dept_name = ac.option.department.name if ac.option and ac.option.department else 'N/A'
            opt_name = ac.option.name if ac.option else 'N/A'
            class_name = ac.name
            title = f'{dept_name}_{opt_name}_{class_name}_attendance'
            rows.append([
                '# Department', '# Option', '# Class', '',
                'Course Code', 'Course Name', 'Rate (%)', 'Total Students', 'Total Sessions', 'Total Slots', 'Covered Seconds'
            ])
            for course in summary['courses']:
                rows.append([
                    dept_name, opt_name, class_name, '',
                    course['course_code'],
                    course['course_name'],
                    course['attendance_rate'] if course['attendance_rate'] is not None else '',
                    course['total_students'],
                    course['total_sessions'],
                    course['total_slots'],
                    course['covered_seconds'],
                ])
        except AcademicClass.DoesNotExist:
            rows.append(['Error', 'Class not found'])
    elif option_id:
        try:
            opt = ProgramOption.objects.select_related('department').get(id=option_id)
            summary = _option_attendance(option_id)
            dept_name = opt.department.name if opt.department else 'N/A'
            opt_name = opt.name
            title = f'{dept_name}_{opt_name}_attendance'
            rows.append([
                '# Department', '# Option', '',
                'Class Name', 'Rate (%)', 'Total Courses', 'Total Slots', 'Covered Seconds'
            ])
            for cls in summary['classes']:
                rows.append([
                    dept_name, opt_name, '',
                    cls.get('class_name', ''),
                    cls['overall_rate'] if cls['overall_rate'] is not None else '',
                    cls['total_courses'],
                    cls['total_slots'],
                    cls['covered_seconds'],
                ])
        except ProgramOption.DoesNotExist:
            rows.append(['Error', 'Option not found'])
    elif department_id:
        try:
            dept = AcademicDepartment.objects.get(id=department_id)
            summary = _department_attendance(department_id)
            dept_name = dept.name
            title = f'{dept_name}_attendance'
            rows.append([
                '# Department', '',
                'Class Name', 'Rate (%)', 'Total Courses', 'Total Slots', 'Covered Seconds'
            ])
            for cls in summary['classes']:
                rows.append([
                    dept_name, '',
                    cls.get('class_name', ''),
                    cls['overall_rate'] if cls['overall_rate'] is not None else '',
                    cls['total_courses'],
                    cls['total_slots'],
                    cls['covered_seconds'],
                ])
        except AcademicDepartment.DoesNotExist:
            rows.append(['Error', 'Department not found'])
    else:
        departments = AcademicDepartment.objects.order_by('name')
        rows.append(['Department Name', 'Rate (%)', 'Total Classes', 'Total Slots', 'Covered Seconds'])
        for dept in departments:
            summary = _department_attendance(str(dept.id))
            rows.append([
                dept.name,
                summary['overall_rate'] if summary['overall_rate'] is not None else '',
                summary['total_classes'],
                summary['total_slots'],
                summary['covered_seconds'],
            ])

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{title}.csv"'
    writer = csv.writer(response)
    for row in rows:
        writer.writerow(row)
    return response


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
@require_http_methods(['POST'])
def admin_create_schedule(request):
    """Create a CourseSchedule from admin dashboard POST (form or JSON).
    Validates overlap for same lecturer and same course.
    """
    from attendance.models import CourseSchedule, Course
    data = request.POST if request.POST else {}
    # support JSON body
    if request.content_type == 'application/json':
        import json
        try:
            raw = request.body if not isinstance(request.body, str) else request.body
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode('utf-8')
            data = json.loads(raw or '{}')
        except Exception:
            data = {}

    course_id = data.get('course_id')
    lecturer_username = data.get('lecturer_username') or None
    class_id = data.get('class_id') or data.get('academic_class') or None
    date_s = data.get('date') or None
    weekday_s = data.get('weekday') or None
    start_time_s = data.get('start_time')
    end_time_s = data.get('end_time')
    try:
        course = Course.objects.get(id=course_id)
    except Course.DoesNotExist:
        return JsonResponse({'detail': 'Invalid course'}, status=400)

    # find lecturer default to course.lecturer
    from accounts.models import CustomUser, WebAuthnCredential
    lecturer = course.lecturer
    if lecturer_username:
        try:
            lecturer = CustomUser.objects.get(username=lecturer_username)
        except CustomUser.DoesNotExist:
            return JsonResponse({'detail': 'Invalid lecturer'}, status=400)

    academic_class = None
    if class_id:
        try:
            academic_class = AcademicClass.objects.get(id=class_id)
        except AcademicClass.DoesNotExist:
            return JsonResponse({'detail': 'Invalid class'}, status=400)

    # parse date/weekday
    slot_date = parse_date(date_s) if date_s else None
    slot_weekday = int(weekday_s) if (weekday_s is not None and weekday_s != '') else None
    if not slot_date and slot_weekday is None:
        return JsonResponse({'detail': 'Either date or weekday must be provided'}, status=400)
    try:
        start_time = parse_time(start_time_s)
        end_time = parse_time(end_time_s)
    except Exception:
        return JsonResponse({'detail': 'Invalid time format'}, status=400)
    if start_time >= end_time:
        return JsonResponse({'detail': 'start_time must be before end_time'}, status=400)

    # location
    try:
        lat = float(data.get('location_lat')) if data.get('location_lat') not in (None, '') else None
        lng = float(data.get('location_lng')) if data.get('location_lng') not in (None, '') else None
        radius = int(data.get('location_radius_metres') or 100)
    except Exception:
        return JsonResponse({'detail': 'Invalid location fields'}, status=400)

    # overlap checks: same lecturer or same course on same date/weekday with overlapping times
    qs = CourseSchedule.objects.all()
    def overlaps(a_start, a_end, b_start, b_end):
        return (a_start < b_end) and (b_start < a_end)

    if slot_date:
        existing = qs.filter(date=slot_date)
        for e in existing:
            if str(e.course_id) == str(course.id) or (e.lecturer_id == lecturer.id):
                if overlaps(start_time, end_time, e.start_time, e.end_time):
                    return JsonResponse({'detail': 'Conflicting schedule exists for same date'}, status=400)
    else:
        existing = qs.filter(weekday=slot_weekday)
        for e in existing:
            if str(e.course_id) == str(course.id) or (e.lecturer_id == lecturer.id):
                if overlaps(start_time, end_time, e.start_time, e.end_time):
                    return JsonResponse({'detail': 'Conflicting recurring schedule exists for same weekday'}, status=400)

    sched = CourseSchedule.objects.create(
        course=course,
        lecturer=lecturer,
        date=slot_date,
        weekday=slot_weekday,
        start_time=start_time,
        end_time=end_time,
        location_lat=lat,
        location_lng=lng,
        location_radius_metres=radius,
        academic_class=academic_class,
    )
    if academic_class:
        course.classes.add(academic_class)
        students = CustomUser.objects.filter(classes=academic_class, role='STUDENT')
        course.enrolled_students.add(*students)

    return JsonResponse({'detail': 'Schedule created', 'id': str(sched.id)})


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
@require_http_methods(['POST'])
def admin_generate_sessions_preview(request):
    """Run the timetable session generator in dry-run mode and return output."""
    data = request.POST if request.POST else {}
    if request.content_type == 'application/json':
        import json
        try:
            raw = request.body if not isinstance(request.body, str) else request.body
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode('utf-8')
            data = json.loads(raw or '{}')
        except Exception:
            data = {}
    from_date = data.get('from') or data.get('from_date') or data.get('start')
    to_date = data.get('to') or data.get('to_date') or data.get('end')
    if not from_date or not to_date:
        return JsonResponse({'detail': 'from and to dates are required'}, status=400)
    buf = io.StringIO()
    try:
        call_command('generate_sessions_from_timetable', '--from', from_date, '--to', to_date, '--dry-run', stdout=buf)
    except Exception as e:
        return JsonResponse({'detail': 'Generator error', 'error': str(e)}, status=500)
    out = buf.getvalue()
    return JsonResponse({'ok': True, 'output': out})


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
@require_http_methods(['POST'])
def admin_generate_sessions_run(request):
    """Run the timetable session generator (actual run) and return output."""
    data = request.POST if request.POST else {}
    if request.content_type == 'application/json':
        import json
        try:
            raw = request.body if not isinstance(request.body, str) else request.body
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.decode('utf-8')
            data = json.loads(raw or '{}')
        except Exception:
            data = {}
    from_date = data.get('from') or data.get('from_date') or data.get('start')
    to_date = data.get('to') or data.get('to_date') or data.get('end')
    if not from_date or not to_date:
        return JsonResponse({'detail': 'from and to dates are required'}, status=400)
    buf = io.StringIO()
    try:
        call_command('generate_sessions_from_timetable', '--from', from_date, '--to', to_date, stdout=buf)
    except Exception as e:
        return JsonResponse({'detail': 'Generator error', 'error': str(e)}, status=500)
    out = buf.getvalue()
    return JsonResponse({'ok': True, 'output': out})




@login_required
def student_attendance_pdf(request):
    """Generate a simple PDF report of the student's recent attendance."""
    recent_attendance_qs = AttendanceRecord.objects.filter(student=request.user).select_related('course').order_by('-submitted_at')[:50]

    # Prefer ReportLab if available for nicer PDFs, otherwise emit a minimal PDF
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
        buffer = BytesIO()
        p = canvas.Canvas(buffer, pagesize=A4)
        width, height = A4
        left = 40
        y = height - 50
        p.setFont('Helvetica-Bold', 14)
        p.drawString(left, y, f"Attendance report for {request.user.username}")
        y -= 30
        p.setFont('Helvetica', 10)
        p.drawString(left, y, f"Generated: {timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M')}")
        y -= 25
        p.setFont('Helvetica-Bold', 10)
        p.drawString(left, y, 'Course')
        p.drawString(left+150, y, 'When')
        p.drawString(left+320, y, 'Status')
        p.drawString(left+400, y, 'Verified')
        p.drawString(left+460, y, 'Tx')
        y -= 20
        p.setFont('Helvetica', 9)
        for att in recent_attendance_qs:
            course = att.course.code if att.course else ''
            when = timezone.localtime(att.submitted_at).strftime('%b %d, %Y %I:%M %p') if att.submitted_at else '-'
            state = 'COMPLETE' if getattr(att, 'signed_out_at', None) else ('PARTIAL' if att.session and att.session.requires_sign_out else 'PRESENT')
            verified = 'Yes' if att.is_verified else 'No'
            tx = getattr(getattr(att, 'blockchain_log', None), 'tx_hash', '') or ''
            if y < 80:
                p.showPage()
                y = height - 50
            p.drawString(left, y, str(course))
            p.drawString(left+150, y, when)
            p.drawString(left+320, y, state)
            p.drawString(left+400, y, verified)
            p.drawString(left+460, y, tx[:20])
            y -= 16
        p.showPage()
        p.save()
        pdf = buffer.getvalue()
        buffer.close()
    except Exception:
        # Minimal PDF fallback: small one-page PDF with plain text
        lines = [f"Attendance report for {request.user.username}", f"Generated: {timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M')}", '']
        for att in recent_attendance_qs:
            course = att.course.code if att.course else ''
            when = timezone.localtime(att.submitted_at).strftime('%Y-%m-%d %H:%M') if att.submitted_at else '-'
            state = 'COMPLETE' if getattr(att, 'signed_out_at', None) else ('PARTIAL' if att.session and att.session.requires_sign_out else 'PRESENT')
            verified = 'Yes' if att.is_verified else 'No'
            tx = getattr(getattr(att, 'blockchain_log', None), 'tx_hash', '') or ''
            lines.append(f"{course} | {when} | {state} | {verified} | {tx}")

        body = "\n".join(lines)
        # create a very small PDF wrapper containing the text in a content stream
        # Note: this is intentionally minimal but valid for basic viewers
        obj1 = b"%PDF-1.4\n"
        content_stream = b"BT /F1 12 Tf 50 700 Td (" + body.encode('utf-8', errors='replace') + b") Tj ET"
        xref = b""
        # Construct a minimal PDF with a single page and raw text stream
        pdf_parts = [obj1]
        pdf_parts.append(b"1 0 obj<< /Type /Catalog /Pages 2 0 R>>endobj\n")
        pdf_parts.append(b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n")
        stream = b"<< /Length %d >>stream\n%s\nendstream\n" % (len(content_stream), content_stream)
        pdf_parts.append(b"3 0 obj<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> /MediaBox [0 0 595 842] /Contents 5 0 R >>endobj\n")
        pdf_parts.append(b"4 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n")
        pdf_parts.append(b"5 0 obj" + stream + b"endobj\n")
        pdf = b"".join(pdf_parts)

    resp = HttpResponse(pdf, content_type='application/pdf')
    resp['Content-Disposition'] = 'attachment; filename=attendance_report.pdf'
    return resp


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
def explorer_view(request):
    """Render the admin explorer page for browsing courses, users, and lecturers."""
    return render(request, 'accounts/explorer.html', {})


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
def admin_manage_view(request):
    """Render the admin management page for academic structure and users."""
    return render(request, 'accounts/admin_manage.html', {})


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
def admin_analytics_view(request):
    """Render the admin analytics and schedule management page."""
    courses = list(Course.objects.select_related('lecturer').order_by('code'))
    classes = list(AcademicClass.objects.select_related('option__department').order_by('name'))
    departments = list(AcademicDepartment.objects.order_by('code').values('id', 'code', 'name'))
    options = list(ProgramOption.objects.select_related('department').order_by('department__code', 'code').values(
        'id', 'code', 'name', 'department_id', 'department__code'
    ))
    lecturers = list(CustomUser.objects.filter(role='LECTURER').order_by('username'))
    context = {
        'courses': courses,
        'classes': classes,
        'departments': departments,
        'options': options,
        'lecturers': lecturers,
    }
    return render(request, 'accounts/admin_analytics.html', context)


class ExplorerUsersAPI(APIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request):
        users = CustomUser.objects.all().values('id', 'username', 'first_name', 'last_name', 'role')
        # include class memberships for students
        out = []
        for u in users:
            # fetch classes for students
            classes = []
            if u['role'] == 'STUDENT':
                classes = list(AcademicClass.objects.filter(students__id=u['id']).values('id', 'name', 'option__department__code'))
            out.append({
                'id': str(u['id']),
                'username': u['username'],
                'first_name': u['first_name'],
                'last_name': u['last_name'],
                'role': u['role'],
                'classes': classes,
            })
        return Response(out)


class ExplorerLecturersAPI(APIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request):
        lecturers = CustomUser.objects.filter(role='LECTURER').values('id', 'username', 'first_name', 'last_name')
        out = []
        for l in lecturers:
            courses = list(Course.objects.filter(lecturer_id=l['id']).values('id', 'code', 'name'))
            out.append({'id': str(l['id']), 'username': l['username'], 'first_name': l['first_name'], 'last_name': l['last_name'], 'courses': courses})
        return Response(out)


class DashboardAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        role = getattr(request.user, 'role', 'STUDENT')
        now = timezone.now()
        if role == 'ADMIN':
            lecturers = list(
                CustomUser.objects.filter(role='LECTURER').values('id', 'username', 'first_name', 'last_name')
            )
            courses = list(
                Course.objects.select_related('lecturer').order_by('code').values(
                    'id', 'code', 'name', 'description', 'lecturer_id', 'lecturer__username', 'is_active'
                )
            )
            data = {
                'users': request.user.__class__.objects.count(),
                'courses': Course.objects.count(),
                'sessions': Session.objects.count(),
                'lecturers': lecturers,
                'course_list': courses,
                'recent_sessions': list(
                    Session.objects.select_related('course', 'lecturer').order_by('-scheduled_started_at')[:5].values(
                        'id', 'course__name', 'lecturer__username', 'scheduled_started_at', 'expires_at', 'is_anchored'
                    )
                ),
            }
            return Response(data)

        if role == 'LECTURER':
            courses = Course.objects.filter(lecturer=request.user).values('id', 'code', 'name')
            active_session = Session.objects.filter(
                lecturer=request.user,
                is_anchored=True,
                scheduled_started_at__lte=now,
                expires_at__gte=now,
            ).values('id', 'qr_token', 'checkout_qr_token', 'requires_sign_out').first()
            # If no time-windowed active session is found, fall back to any session marked active
            if not active_session:
                active_session = Session.objects.filter(
                    lecturer=request.user,
                    is_anchored=True,
                ).order_by('-scheduled_started_at').values('id', 'qr_token').first()
            lecturer_info = {'id': str(request.user.id), 'username': request.user.username, 'full_name': request.user.get_full_name()}

            # If there's an active session, include timestamps, enrolled students and current attendance
            active_session_details = None
            if active_session:
                try:
                    sess = Session.objects.select_related('course').get(id=active_session['id'])
                    enrolled = list(sess.course.enrolled_students.values('id', 'username', 'first_name', 'last_name'))
                    attendance_qs = AttendanceRecord.objects.filter(session=sess).select_related('student').order_by('-submitted_at')
                    attendance = [
                        {
                            'id': str(a.id),
                            'student_id': a.student_id,
                            'student_username': a.student.username,
                            'submitted_at': a.submitted_at.isoformat() if a.submitted_at else None,
                            'blockchain_hash': a.blockchain_hash,
                            'is_verified': a.is_verified,
                            'signed_out_at': a.signed_out_at.isoformat() if a.signed_out_at else None,
                            'attendance_state': 'COMPLETE' if a.signed_out_at else ('PARTIAL' if sess.requires_sign_out else 'PRESENT'),
                        }
                        for a in attendance_qs
                    ]
                    active_session_details = {
                        'id': str(sess.id),
                        'qr_token': sess.qr_token,
                        'checkout_qr_token': sess.checkout_qr_token,
                        'requires_sign_out': sess.requires_sign_out,
                        'started_at': sess.started_at.isoformat() if sess.started_at else None,
                        'expires_at': sess.expires_at.isoformat() if sess.expires_at else None,
                        'course_id': str(sess.course_id),
                        'enrolled_students': enrolled,
                        'attendance': attendance,
                    }
                except Session.DoesNotExist:
                    active_session_details = None

            return Response({'lecturer': lecturer_info, 'courses': list(courses), 'active_session': active_session_details})

        # student
        enrolled = Course.objects.filter(_student_course_q(request.user)).distinct().values('id', 'code', 'name')
        recent_attendance = AttendanceRecord.objects.filter(student=request.user).order_by('-submitted_at')[:10].values('id', 'session_id', 'blockchain_hash', 'is_verified', 'submitted_at')
        # include any active sessions for student's enrolled courses so frontends can auto-show QR
        active_sessions = Session.objects.filter(
            _student_session_q(request.user),
            is_anchored=True,
            scheduled_started_at__lte=now,
            expires_at__gte=now,
        ).distinct().values('id', 'qr_token', 'course_id')
        return Response({'enrolled': list(enrolled), 'recent_attendance': list(recent_attendance), 'active_sessions': list(active_sessions)})


class DashboardMetricsAPI(APIView):
    """Return lightweight metrics for dashboard charts (lecturer + admin)."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        role = getattr(request.user, 'role', 'STUDENT')
        from attendance.models import Session as SessionModel, AttendanceRecord, BlockchainLog

        if role == 'LECTURER':
            sessions = (
                SessionModel.objects.filter(lecturer=request.user)
                .select_related('course')
                .order_by('-scheduled_started_at')[:8]
            )
        elif role == 'ADMIN':
            sessions = (
                SessionModel.objects.select_related('course')
                .order_by('-scheduled_started_at')[:8]
            )
        elif role == 'STUDENT':
            sessions = []
        else:
            return Response({'detail': 'Forbidden.'}, status=403)

        out = []
        for s in sessions:
            total = AttendanceRecord.objects.filter(session=s).count()
            verified = AttendanceRecord.objects.filter(session=s, is_verified=True).count()
            pending = BlockchainLog.objects.filter(attendance_record__session=s, status='PENDING').count()
            out.append(
                {
                    'session_id': str(s.id),
                    'course_code': s.course.code if s.course else None,
                    'started_at': s.scheduled_started_at.isoformat() if s.scheduled_started_at else None,
                    'attendance_count': total,
                    'verified_count': verified,
                    'pending_anchors': pending,
                    'attendance_rate': _session_attendance_rate(s),
                }
            )

        # also include per-course attendance rates for admin/lecturer
        per_course = []
        from attendance.models import Course as CourseModel
        if role == 'ADMIN':
            courses = CourseModel.objects.all()[:8]
        elif role == 'LECTURER':
            courses = CourseModel.objects.filter(lecturer=request.user)[:8]
        else:
            courses = CourseModel.objects.filter(_student_course_q(request.user)).distinct()[:8]

        for c in courses:
            summary = _course_attendance_overall(c)
            attendance_summary = 'No data'
            if summary['attendance_rate'] is not None:
                attendance_summary = f"{summary['attendance_rate']}% attendance"
            elif summary['student_count']:
                attendance_summary = f"{summary['student_count']} students assigned"
            # last session timestamp
            last_sess = SessionModel.objects.filter(course=c).order_by('-started_at').first()
            last_session_at = last_sess.started_at.isoformat() if last_sess and last_sess.started_at else None
            # recent attendance series (chronological oldest->newest)
            recent_qs = list(SessionModel.objects.filter(course=c).order_by('-started_at')[:6])
            recent_series = []
            for ss in reversed(recent_qs):
                recent_series.append(AttendanceRecord.objects.filter(session=ss).count())
            # whether there's an active session now
            active_session = SessionModel.objects.filter(course=c, is_anchored=True, scheduled_started_at__lte=timezone.now(), expires_at__gte=timezone.now()).exists()
            per_course.append({
                'course_id': str(c.id),
                'course_name': c.name,
                'code': c.code,
                'enrolled': summary['student_count'],
                'attended_distinct': AttendanceRecord.objects.filter(course=c).values('student').distinct().count(),
                'attendance_rate': summary['attendance_rate'],
                'attendance_summary': attendance_summary,
                'last_session_at': last_session_at,
                'last_session_id': str(last_sess.id) if last_sess else None,
                'recent_series': recent_series,
                'active_session': active_session,
            })

        # if student, include recent history
        student_history = None
        if role == 'STUDENT':
            student_qs = AttendanceRecord.objects.filter(student=request.user).select_related('session', 'course').order_by('-submitted_at')[:12]
            student_history = [
                {
                    'attendance_id': str(a.id),
                    'course_code': a.course.code if a.course else None,
                    'session_id': str(a.session_id) if a.session_id else None,
                    'submitted_at': a.submitted_at.isoformat() if a.submitted_at else None,
                    'is_verified': a.is_verified,
                    'blockchain_hash': a.blockchain_hash,
                }
                for a in student_qs
            ]

        return Response({'sessions': out, 'per_course': per_course, 'student_history': student_history})


class AdminUserCreateView(APIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request):
        ser = AdminUserCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        user = ser.save()
        if user.role == 'STUDENT':
            _sync_course_students_for_classes(list(user.classes.all()))
        return Response(
            {
                'id': str(user.id),
                'username': user.username,
                'role': user.role,
                'department': _department_payload(user.department),
                'classes': _classes_payload_for_user(user) if user.role == 'STUDENT' else [],
            },
            status=status.HTTP_201_CREATED,
        )


class AdminUsersAPI(APIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request, user_id=None):
        if user_id:
            user = get_object_or_404(CustomUser.objects.select_related('department'), id=user_id)
            return Response({
                'id': str(user.id),
                'username': user.username,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'email': user.email,
                'role': user.role,
                'is_active_account': user.is_active_account,
                'department': _department_payload(user.department),
                'department_id': str(user.department_id) if user.department_id else None,
                'classes': _classes_payload_for_user(user) if user.role == 'STUDENT' else [],
            })
        users = CustomUser.objects.select_related('department').all().order_by('username')
        out = []
        for user in users:
            classes = _classes_payload_for_user(user) if user.role == 'STUDENT' else []
            out.append({
                'id': str(user.id),
                'username': user.username,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'email': user.email,
                'role': user.role,
                'is_active_account': user.is_active_account,
                'department': _department_payload(user.department),
                'department_id': str(user.department_id) if user.department_id else None,
                'classes': classes,
            })
        return Response(out)

    def patch(self, request, user_id):
        user = get_object_or_404(CustomUser, id=user_id)
        previous_classes = list(user.classes.all())
        for field in ['username', 'first_name', 'last_name', 'email', 'role']:
            if field in request.data:
                setattr(user, field, request.data.get(field, getattr(user, field)))
        role = getattr(user, 'role', 'STUDENT')
        department_id = request.data.get('department_id', user.department_id)
        class_ids = request.data.get('class_ids')

        if role == 'LECTURER':
            if not department_id:
                return Response({'department_id': ['Department is required for lecturers.']}, status=status.HTTP_400_BAD_REQUEST)
            if not AcademicDepartment.objects.filter(id=department_id).exists():
                return Response({'department_id': ['Department not found.']}, status=status.HTTP_400_BAD_REQUEST)
            user.department_id = department_id
        elif role == 'STUDENT':
            user.department = None
            if class_ids is not None:
                classes = AcademicClass.objects.filter(id__in=class_ids)
                if classes.count() != len(set(class_ids)):
                    return Response({'class_ids': ['One or more classes were not found.']}, status=status.HTTP_400_BAD_REQUEST)
            else:
                classes = user.classes.all()
            if not classes.exists():
                return Response({'class_ids': ['At least one class is required for students.']}, status=status.HTTP_400_BAD_REQUEST)
        else:
            if department_id and not AcademicDepartment.objects.filter(id=department_id).exists():
                return Response({'department_id': ['Department not found.']}, status=status.HTTP_400_BAD_REQUEST)
            user.department_id = department_id or None
        if 'password' in request.data and request.data.get('password'):
            user.set_password(request.data.get('password'))
        if 'is_active_account' in request.data:
            user.is_active_account = bool(request.data.get('is_active_account'))
        user.save()
        if user.role == 'STUDENT' and class_ids is not None:
            user.classes.set(classes)
            _sync_course_students_for_classes(list(classes) + previous_classes)
        elif user.role != 'STUDENT':
            user.classes.clear()
            _sync_course_students_for_classes(previous_classes)
        return Response({
            'id': str(user.id),
            'username': user.username,
            'role': user.role,
            'department': _department_payload(user.department),
            'classes': _classes_payload_for_user(user) if user.role == 'STUDENT' else [],
        })

    def delete(self, request, user_id):
        user = get_object_or_404(CustomUser, id=user_id)
        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AdminUserCsvImportView(APIView):
    permission_classes = [IsAuthenticated, IsAdmin]

    def post(self, request):
        upload = request.FILES.get('file')
        if not upload:
            return Response({'detail': 'CSV file is required.'}, status=status.HTTP_400_BAD_REQUEST)

        decoded = upload.read().decode('utf-8-sig')
        reader = csv.DictReader(io.StringIO(decoded))
        created = []
        errors = []

        for row_number, row in enumerate(reader, start=2):
            username = (row.get('username') or '').strip()
            password = (row.get('password') or '').strip() or 'pass1234'
            role = (row.get('role') or 'STUDENT').strip().upper()
            if not username:
                errors.append({'row': row_number, 'error': 'username is required'})
                continue

            payload = {
                'username': username,
                'password': password,
                'role': role if role in {'ADMIN', 'LECTURER', 'STUDENT'} else 'STUDENT',
                'email': (row.get('email') or '').strip(),
                'first_name': (row.get('first_name') or '').strip(),
                'last_name': (row.get('last_name') or '').strip(),
            }
            raw_department_id = (row.get('department_id') or '').strip()
            if raw_department_id:
                payload['department_id'] = raw_department_id

            class_ids = []
            raw_class_ids = (row.get('class_ids') or '').strip()
            if raw_class_ids:
                class_ids = [c.strip() for c in raw_class_ids.split(',') if c.strip()]
            payload['class_ids'] = class_ids

            serializer = AdminUserCreateSerializer(data=payload)
            if not serializer.is_valid():
                errors.append({'row': row_number, 'username': username, 'error': serializer.errors})
                continue

            user = serializer.save()
            if user.role == 'STUDENT':
                _sync_course_students_for_classes(list(user.classes.all()))
            created.append({'id': str(user.id), 'username': user.username, 'role': user.role})

        return Response({'created': created, 'errors': errors, 'created_count': len(created), 'error_count': len(errors)})


class LiveSessionsAPI(APIView):
    """
    GET /accounts/dashboard/live/

    Real-time snapshot scoped by role:
      ADMIN   : all active sessions + missed timetable slots today
      LECTURER: active session with live feed + upcoming (including overdue-unopened)
      STUDENT : open sessions for enrolled courses + check-in status
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from attendance.models import CourseSchedule
        from django.db import models as db_models
        user = request.user
        role = getattr(user, 'role', 'STUDENT')
        now = timezone.now()
        today = now.date()

        if role == 'ADMIN':
            return self._admin_snapshot(now, today)
        elif role == 'LECTURER':
            return self._lecturer_snapshot(user, now)
        else:
            return self._student_snapshot(user, now)

    def _admin_snapshot(self, now, today):
        from attendance.models import CourseSchedule
        from django.db import models as db_models

        # Include live sessions that were opened directly without a scheduled
        # start timestamp. Some sessions are created or opened by admin/lecturer
        # and only have `started_at` set, so use it as a fallback.
        active_qs = (
            Session.objects
            .filter(is_anchored=True, expires_at__gte=now)
            .filter(db_models.Q(scheduled_started_at__lte=now) | db_models.Q(started_at__lte=now))
            .select_related('course', 'lecturer')
            .order_by('expires_at')
        )
        active_sessions = []
        for s in active_qs:
            enrolled = s.course.enrolled_students.count() if s.course else 0
            present = AttendanceRecord.objects.filter(session=s).count()
            active_sessions.append({
                'id': str(s.id),
                'course_code': s.course.code if s.course else '—',
                'course_name': s.course.name if s.course else '—',
                'course_id': str(s.course_id) if s.course_id else None,
                'lecturer': (s.lecturer.get_full_name() or s.lecturer.username) if s.lecturer else '—',
                'started_at': timezone.localtime(s.scheduled_started_at).strftime('%H:%M') if s.scheduled_started_at else '-',
                'expires_at': timezone.localtime(s.expires_at).strftime('%H:%M') if s.expires_at else '-',
                'present': present,
                'enrolled': enrolled,
                'pct': round((present / enrolled) * 100) if enrolled else 0,
                'location_set': bool(s.location_lat and s.location_lng),
            })

        today_weekday = today.weekday()
        todays_schedules = (
            CourseSchedule.objects
            .filter(db_models.Q(date=today) | db_models.Q(weekday=today_weekday))
            .select_related('course', 'lecturer')
        )
        missed = []
        for sched in todays_schedules:
            never_opened = Session.objects.filter(
                course=sched.course,
                lecturer=sched.lecturer,
                started_at__date=today,
                is_active=False,
                closed_at__isnull=True,
            ).exists()
            if never_opened:
                missed.append({
                    'course_code': sched.course.code if sched.course else '—',
                    'course_name': sched.course.name if sched.course else '—',
                    'lecturer': (sched.lecturer.get_full_name() or sched.lecturer.username) if sched.lecturer else '—',
                    'slot': f"{sched.start_time.strftime('%H:%M')} – {sched.end_time.strftime('%H:%M')}",
                })

        closed_today = Session.objects.filter(scheduled_started_at__date=today, is_anchored=False, closed_at__isnull=False).count()
        upcoming_today = Session.objects.filter(scheduled_started_at__date=today, scheduled_started_at__gt=now, is_anchored=False).count()

        return Response({
            'role': 'ADMIN',
            'as_of': now.isoformat(),
            'active_count': len(active_sessions),
            'missed_count': len(missed),
            'closed_today': closed_today,
            'upcoming_today': upcoming_today,
            'active_sessions': active_sessions,
            'missed_sessions': missed,
        })

    def _lecturer_snapshot(self, user, now):
        from django.db import models as db_models

        grace_cutoff = now - timedelta(minutes=10)
        active_session = (
            Session.objects
            .filter(lecturer=user, is_anchored=True, started_at__lte=now)
            .filter(models.Q(expires_at__gte=now) | (models.Q(expires_at__gte=grace_cutoff) & models.Q(requires_sign_out=True)))
            .select_related('course', 'academic_class')
            .first()
        )

        if not active_session:
            today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            upcoming_qs = (
                Session.objects
                .filter(lecturer=user, is_anchored=False, closed_at__isnull=True)
                .filter(
                    db_models.Q(started_at__gte=now) |
                    db_models.Q(started_at__gte=today_start, expires_at__gte=now)
                )
                .select_related('course', 'academic_class')
                .order_by('started_at')
            )
            upcoming_list = []
            for u in upcoming_qs[:5]:
                upcoming_list.append({
                    'id': str(u.id),
                    'course_code': u.course.code if u.course else '—',
                    'course_name': u.course.name if u.course else '—',
                    'class_name': u.academic_class.name if getattr(u, 'academic_class', None) else '—',
                    'course_id': str(u.course_id) if u.course_id else None,
                    'starts_at': timezone.localtime(u.started_at).strftime('%H:%M') if u.started_at else '—',
                    'expires_at': timezone.localtime(u.expires_at).strftime('%H:%M') if u.expires_at else '—',
                    'overdue': u.started_at < now if u.started_at else False,
                })
            return Response({
                'role': 'LECTURER',
                'as_of': now.isoformat(),
                'active_session': None,
                'upcoming': upcoming_list[0] if upcoming_list else None,
                'upcoming_sessions': upcoming_list,
            })

        enrolled = active_session.course.enrolled_students.count() if active_session.course else 0
        records_qs = (
            AttendanceRecord.objects
            .filter(session=active_session)
            .select_related('student')
            .order_by('-submitted_at')
        )
        present = records_qs.count()
        feed = []
        for att in records_qs[:20]:
            try:
                bc_status = att.blockchain_log.status
            except Exception:
                bc_status = 'PENDING'
            feed.append({
                'id': str(att.id),
                'student': att.student.get_full_name() or att.student.username,
                'submitted_at': timezone.localtime(att.submitted_at).strftime('%H:%M'),
                'blockchain_status': bc_status,
                'signed_out': bool(att.signed_out_at),
            })
        secs_remaining = max(0, int((active_session.expires_at - now).total_seconds())) if active_session.expires_at else 0

        qr_data_uri = build_dynamic_qr_data_uri(active_session, now=now)
        qr_mode = get_session_qr_mode(active_session, now=now)
        return Response({
            'role': 'LECTURER',
            'as_of': now.isoformat(),
            'active_session': {
                'id': str(active_session.id),
                'course_code': active_session.course.code if active_session.course else '—',
                'course_name': active_session.course.name if active_session.course else '—',
                'class_name': active_session.academic_class.name if getattr(active_session, 'academic_class', None) else '—',
                'course_id': str(active_session.course_id) if active_session.course_id else None,
                'started_at': timezone.localtime(active_session.started_at).strftime('%H:%M') if active_session.started_at else '-',
                'expires_at': timezone.localtime(active_session.expires_at).strftime('%H:%M') if active_session.expires_at else '-',
                'secs_remaining': secs_remaining,
                'present': present,
                'enrolled': enrolled,
                'pct': round((present / enrolled) * 100) if enrolled else 0,
                'requires_sign_out': active_session.requires_sign_out,
                'location_set': bool(active_session.location_lat and active_session.location_lng),
                'qr_data_uri': qr_data_uri,
                'qr_mode': qr_mode,
            },
            'feed': feed,
            'upcoming': None,
            'upcoming_sessions': [],
        })

    def _student_snapshot(self, user, now):
        # Include sessions that are anchored and either have a scheduled start
        # or were started directly (started_at). This ensures sessions created
        # by admins or opened without `scheduled_started_at` still appear for
        # enrolled students while active.
        grace_cutoff = now - timedelta(minutes=10)
        open_qs = (
            Session.objects
            .filter(_student_session_q(user), is_anchored=True)
            .filter(
                models.Q(expires_at__gte=now) |
                (models.Q(expires_at__gte=grace_cutoff) & models.Q(requires_sign_out=True))
            )
            .filter(models.Q(scheduled_started_at__lte=now) | models.Q(started_at__lte=now))
            .distinct()
            .select_related('course', 'academic_class')
            .order_by('expires_at')
        )
        upcoming_qs = (
            Session.objects
            .filter(_student_session_q(user), is_anchored=False, closed_at__isnull=True, )
            .filter(models.Q(scheduled_started_at__gte=now) | models.Q(started_at__gte=now))
            .distinct()
            .select_related('course', 'academic_class')
            .order_by('scheduled_started_at')[:5]
        )
        sessions = []
        for s in open_qs:
            user_att = AttendanceRecord.objects.filter(session=s, student=user).first()
            secs_remaining = max(0, int((s.expires_at - now).total_seconds())) if s.expires_at else 0
            sessions.append({
                'id': str(s.id),
                'course_code': s.course.code if s.course else '—',
                'course_name': s.course.name if s.course else '—',
                'class_name': s.academic_class.name if getattr(s, 'academic_class', None) else None,
                'expires_at': timezone.localtime(s.expires_at).strftime('%H:%M') if s.expires_at else '—',
                'secs_remaining': secs_remaining,
                'checked_in': bool(user_att),
                'signed_out': bool(getattr(user_att, 'signed_out_at', None)) if user_att else False,
                'requires_sign_out': s.requires_sign_out,
            })
        upcoming_sessions = [
            {
                'id': str(s.id),
                'course_code': s.course.code if s.course else '—',
                'course_name': s.course.name if s.course else '—',
                'class_name': s.academic_class.name if getattr(s, 'academic_class', None) else None,
                'starts_at': timezone.localtime(s.scheduled_started_at).strftime('%H:%M') if s.scheduled_started_at else '—',
                'expires_at': timezone.localtime(s.expires_at).strftime('%H:%M') if s.expires_at else '—',
            }
            for s in upcoming_qs
        ]
        return Response({
            'role': 'STUDENT',
            'as_of': now.isoformat(),
            'open_sessions': sessions,
            'open_count': len(sessions),
            'upcoming_sessions': upcoming_sessions,
            'upcoming_count': len(upcoming_sessions),
        })


@login_required
@user_passes_test(lambda u: getattr(u, 'role', '') == 'ADMIN')
def integrity_audit_view(request):
    """Render the attendance integrity audit dashboard."""
    return render(request, 'accounts/integrity_audit.html')


class AttendanceIntegrityCheckAPI(APIView):
    """
    Verify integrity of a single attendance record.
    
    GET /accounts/dashboard/attendance/verify/{record_id}/
    
    Returns hash comparison and tampering status.
    """
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request, record_id):
        from attendance.integrity import verify_record_integrity
        result = verify_record_integrity(record_id)
        return Response(result)


class AttendanceIntegrityBatchAPI(APIView):
    """
    Verify integrity of multiple attendance records.
    
    GET /accounts/dashboard/attendance/verify/batch/
    Query params:
        - record_ids: comma-separated list of record IDs
        - session_id: check all records in a session
        - course_id: check all records in a course
        - limit: max records to check (default 100, max 1000)
    
    Returns batch summary with per-record results.
    """
    permission_classes = [IsAuthenticated, IsAdmin]

    def get(self, request):
        from attendance.integrity import verify_records_batch

        record_ids_param = request.GET.get('record_ids')
        session_id = request.GET.get('session_id')
        course_id = request.GET.get('course_id')
        try:
            limit = int(request.GET.get('limit', 100))
        except (TypeError, ValueError):
            return Response({'detail': 'limit must be a whole number.'}, status=status.HTTP_400_BAD_REQUEST)
        limit = max(1, min(limit, 1000))

        record_ids = None
        if record_ids_param:
            record_ids = [record_id.strip() for record_id in record_ids_param.split(',') if record_id.strip()]

        result = verify_records_batch(
            record_ids=record_ids,
            session_id=session_id,
            course_id=course_id,
            limit=limit,
        )
        return Response(result)
