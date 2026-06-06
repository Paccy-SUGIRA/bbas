import base64
import hashlib
import json
import threading
import uuid
from datetime import timedelta
from io import BytesIO

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework import status
import qrcode

from accounts.models import CustomUser
from accounts.permissions import IsAdmin
from accounts.permissions import IsLecturer
from .serializers import (
	CourseCreateSerializer,
	SessionCreateSerializer,
	SubmitAttendanceSerializer,
)
from .models import (
	AttendanceRecord,
	BlockchainLog,
	Course,
	Session as SessionModel,
	AcademicDepartment,
	ProgramOption,
	AcademicClass,
)
from .serializers import (
	AcademicDepartmentSerializer,
	ProgramOptionSerializer,
	AcademicClassSerializer,
	CourseAssignClassesSerializer,
)
from blockchain_integration.services import anchor_attendance_hash


def _student_belongs_to_course(course, user):
	return (
		course.enrolled_students.filter(id=user.id).exists()
		or course.classes.filter(students=user).exists()
		or course.schedules.filter(academic_class__students=user).exists()
	)


def _effective_course_classes(course):
	classes_by_id = {}
	for cls in course.classes.all():
		classes_by_id[str(cls.id)] = cls
	for schedule in course.schedules.all():
		if schedule.academic_class:
			classes_by_id[str(schedule.academic_class.id)] = schedule.academic_class
	return list(classes_by_id.values())


class BlockchainStatusView(APIView):
	permission_classes = [IsAuthenticated]

	def get(self, request, attendance_id):
		try:
			record = AttendanceRecord.objects.get(id=attendance_id)
		except AttendanceRecord.DoesNotExist:
			return Response({'detail': 'Attendance record not found.'}, status=status.HTTP_404_NOT_FOUND)

		# Only allow the student who owns the record or admins
		if getattr(request.user, 'role', '') != 'ADMIN' and record.student_id != request.user.id:
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		log = getattr(record, 'blockchain_log', None)
		if not log:
			return Response({'status': 'NOT_FOUND'})

		return Response({'status': log.status, 'tx_hash': log.tx_hash, 'block_number': log.block_number, 'error_message': log.error_message})

	def post(self, request, attendance_id):
		"""Trigger a manual retry of anchoring for an attendance record.

		Allowed for admins or the lecturer of the session the record belongs to.
		"""
		try:
			record = AttendanceRecord.objects.select_related('session').get(id=attendance_id)
		except AttendanceRecord.DoesNotExist:
			return Response({'detail': 'Attendance record not found.'}, status=status.HTTP_404_NOT_FOUND)

		# permission check: admin or session lecturer
		if getattr(request.user, 'role', '') != 'ADMIN' and record.session.lecturer_id != request.user.id:
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		# mark or create blockchain log as PENDING
		log, created = BlockchainLog.objects.update_or_create(
			attendance_record=record,
			defaults={'status': 'PENDING', 'tx_hash': None, 'block_number': None, 'error_message': None},
		)

		# enqueue background anchor
		student_id_hash = hashlib.sha256(f'student:{record.student_id}'.encode('utf-8')).hexdigest()
		transaction.on_commit(
			lambda: threading.Thread(
				target=_background_anchor,
				args=(str(record.id), str(record.session_id), student_id_hash, record.blockchain_hash),
				daemon=True,
			).start()
		)

		return Response({'detail': 'Re-anchor queued.', 'attendance_id': str(record.id), 'blockchain_status': 'PENDING'})


class CloseSessionView(APIView):
	permission_classes = [IsAuthenticated, IsLecturer]

	def post(self, request, session_id):
		try:
			session = SessionModel.objects.get(id=session_id)
		except SessionModel.DoesNotExist:
			return Response({'detail': 'Session not found.'}, status=status.HTTP_404_NOT_FOUND)

		# Only the lecturer assigned to the session may close it
		if session.lecturer_id != request.user.id and getattr(request.user, 'role', '') != 'ADMIN':
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		session.is_active = False
		session.closed_at = timezone.now()
		session.save(update_fields=['is_active', 'closed_at'])
		return Response({'detail': 'Session closed.'})


class EnableSessionSignOutView(APIView):
	permission_classes = [IsAuthenticated, IsLecturer]

	def post(self, request, session_id):
		try:
			session = SessionModel.objects.get(id=session_id)
		except SessionModel.DoesNotExist:
			return Response({'detail': 'Session not found.'}, status=status.HTTP_404_NOT_FOUND)

		if session.lecturer_id != request.user.id and getattr(request.user, 'role', '') != 'ADMIN':
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		if session.closed_at:
			return Response({'detail': 'Closed sessions cannot enable second scan.'}, status=status.HTTP_400_BAD_REQUEST)

		if not session.checkout_qr_token:
			session.checkout_qr_token = str(uuid.uuid4())
		session.requires_sign_out = True
		session.save(update_fields=['checkout_qr_token', 'requires_sign_out'])

		img = qrcode.make(session.checkout_qr_token)
		buffer = BytesIO()
		img.save(buffer, format='PNG')
		qr_b64 = base64.b64encode(buffer.getvalue()).decode()

		return Response({
			'detail': 'Second scan enabled.',
			'session_id': str(session.id),
			'requires_sign_out': True,
			'checkout_qr_token': session.checkout_qr_token,
			'checkout_qr_code': qr_b64,
		})


class OpenSessionView(APIView):
	permission_classes = [IsAuthenticated, IsLecturer]

	def post(self, request, session_id):
		try:
			session = SessionModel.objects.get(id=session_id)
		except SessionModel.DoesNotExist:
			return Response({'detail': 'Session not found.'}, status=status.HTTP_404_NOT_FOUND)

		if session.lecturer_id != request.user.id and getattr(request.user, 'role', '') != 'ADMIN':
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		try:
			location_lat = float(request.data.get('location_lat'))
			location_lng = float(request.data.get('location_lng'))
			location_radius_metres = int(request.data.get('location_radius_metres') or session.location_radius_metres or 100)
		except Exception:
			return Response({'detail': 'Valid location_lat and location_lng are required.'}, status=status.HTTP_400_BAD_REQUEST)

		now = timezone.now()
		session.location_lat = location_lat
		session.location_lng = location_lng
		session.location_radius_metres = location_radius_metres
		session.is_active = True
		if not session.started_at or session.started_at > now:
			session.started_at = now
		if not session.expires_at or session.expires_at < now:
			session.expires_at = now + timedelta(minutes=15)
		session.save(update_fields=['location_lat', 'location_lng', 'location_radius_metres', 'is_active', 'started_at', 'expires_at'])

		return Response({
			'detail': 'Session opened.',
			'session_id': str(session.id),
			'is_active': session.is_active,
			'started_at': session.started_at.isoformat() if session.started_at else None,
			'expires_at': session.expires_at.isoformat() if session.expires_at else None,
		})


class SessionAttendanceView(APIView):
	permission_classes = [IsAuthenticated, IsLecturer]

	def get(self, request, session_id):
		try:
			session = SessionModel.objects.get(id=session_id)
		except SessionModel.DoesNotExist:
			return Response({'detail': 'Session not found.'}, status=status.HTTP_404_NOT_FOUND)

		# Only session lecturer or admin may view
		if session.lecturer_id != request.user.id and getattr(request.user, 'role', '') != 'ADMIN':
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		records = session.attendance_records.select_related('student').all().values(
			'id', 'student__username', 'submitted_at', 'blockchain_hash', 'is_verified'
		)
		# attach blockchain log status
		out = []
		for r in records:
			record = AttendanceRecord.objects.filter(id=r['id']).only('submitted_at', 'signed_out_at').first()
			rec = {
				'id': str(r['id']),
				'student': r['student__username'],
				'submitted_at': r['submitted_at'],
				'blockchain_hash': r['blockchain_hash'],
				'is_verified': r['is_verified'],
				'signed_out_at': record.signed_out_at.isoformat() if record and record.signed_out_at else None,
				'attendance_state': 'COMPLETE' if record and record.signed_out_at else ('PARTIAL' if session.requires_sign_out else 'PRESENT'),
				'blockchain_status': None,
				'tx_hash': None,
			}
			try:
				log = BlockchainLog.objects.get(attendance_record_id=r['id'])
				rec['blockchain_status'] = log.status
				rec['tx_hash'] = log.tx_hash
			except BlockchainLog.DoesNotExist:
				rec['blockchain_status'] = None
			out.append(rec)

		return Response({'session_id': str(session.id), 'attendance': out})


class SignOutAttendanceView(APIView):
	"""Allow the session lecturer, admin, or the attendance owner (student) to mark an attendance record as signed out.

	Students may sign themselves out only when the session has `requires_sign_out=True`.
	"""
	permission_classes = [IsAuthenticated]

	def post(self, request, attendance_id):
		try:
			record = AttendanceRecord.objects.select_related('session').get(id=attendance_id)
		except AttendanceRecord.DoesNotExist:
			return Response({'detail': 'Attendance record not found.'}, status=status.HTTP_404_NOT_FOUND)

		# allow admin, session lecturer, or the student who owns the record
		user_role = getattr(request.user, 'role', '')
		is_admin = user_role == 'ADMIN'
		is_lecturer = record.session.lecturer_id == request.user.id
		is_owner = record.student_id == request.user.id
		if not (is_admin or is_lecturer or is_owner):
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		# Students can only sign out themselves when the session requires sign-out
		if is_owner and not record.session.requires_sign_out:
			return Response({'detail': 'Sign-out not enabled for this session.'}, status=status.HTTP_400_BAD_REQUEST)

		if record.signed_out_at:
			return Response({'detail': 'Already signed out.', 'signed_out_at': record.signed_out_at}, status=status.HTTP_200_OK)

		record.signed_out_at = timezone.now()
		record.save(update_fields=['signed_out_at'])

		return Response({'attendance_id': str(record.id), 'signed_out_at': record.signed_out_at.isoformat()})


class AdminCourseCreateView(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request):
		courses = Course.objects.select_related('lecturer').prefetch_related('classes__option__department', 'schedules__academic_class__option__department').order_by('code')[:200]
		return Response([
			{
				'id': str(course.id),
				'code': course.code,
				'name': course.name,
				'description': course.description,
				'lecturer_id': str(course.lecturer_id) if course.lecturer_id else None,
				'lecturer_username': course.lecturer.username if course.lecturer else None,
				'lecturer_full_name': course.lecturer.get_full_name() if course.lecturer else None,
				'lecturer_department': {
					'id': str(course.lecturer.department_id),
					'code': course.lecturer.department.code,
					'name': course.lecturer.department.name,
				} if course.lecturer and course.lecturer.department else None,
				'classes': [
					{
						'id': str(cls.id),
						'name': cls.name,
						'option': cls.option.code,
						'department': cls.option.department.code,
					}
					for cls in _effective_course_classes(course)
				],
				'classes_count': len(_effective_course_classes(course)),
				'enrolled_students_count': course.enrolled_students.count(),
				'sessions_count': course.sessions.count(),
				'is_active': course.is_active,
			}
			for course in courses
		])

	def post(self, request):
		serializer = CourseCreateSerializer(data=request.data)
		serializer.is_valid(raise_exception=True)
		data = serializer.validated_data
		lecturer = CustomUser.objects.get(id=data['lecturer_id'], role='LECTURER')
		course, created = Course.objects.update_or_create(
			code=data['code'],
			defaults={
				'name': data['name'],
				'description': data.get('description', ''),
				'lecturer': lecturer,
				'is_active': data.get('is_active', True),
			},
		)
		if 'class_ids' in data:
			classes = AcademicClass.objects.filter(id__in=data.get('class_ids') or [])
			course.classes.set(classes)
			students = CustomUser.objects.filter(classes__in=classes, role='STUDENT').distinct()
			course.enrolled_students.set(students)
		return Response(
			{
				'detail': 'Course created successfully.' if created else 'Course updated successfully.',
				'course': {
					'id': str(course.id),
					'code': course.code,
					'name': course.name,
					'description': course.description,
					'lecturer_id': str(course.lecturer_id),
					'lecturer_username': course.lecturer.username,
					'lecturer_department': {
						'id': str(course.lecturer.department_id),
						'code': course.lecturer.department.code,
						'name': course.lecturer.department.name,
					} if course.lecturer.department else None,
					'is_active': course.is_active,
					'classes': [
						{
							'id': str(cls.id),
							'name': cls.name,
							'option': cls.option.code,
							'department': cls.option.department.code,
						}
						for cls in course.classes.select_related('option__department').all()
					],
				},
			},
			status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
		)

	def patch(self, request, course_id):
		course = get_object_or_404(Course, id=course_id)
		payload = {
			'code': request.data.get('code', course.code),
			'name': request.data.get('name', course.name),
			'description': request.data.get('description', course.description),
			'lecturer_id': request.data.get('lecturer_id', course.lecturer_id),
			'is_active': request.data.get('is_active', course.is_active),
			'class_ids': request.data.get('class_ids', [str(cls.id) for cls in course.classes.all()]),
		}
		serializer = CourseCreateSerializer(data=payload)
		serializer.is_valid(raise_exception=True)
		data = serializer.validated_data
		lecturer = CustomUser.objects.get(id=data['lecturer_id'], role='LECTURER')
		course.code = data['code']
		course.name = data['name']
		course.description = data.get('description', '')
		course.lecturer = lecturer
		course.is_active = data.get('is_active', True)
		course.save()
		if 'class_ids' in data:
			classes = AcademicClass.objects.filter(id__in=data.get('class_ids') or [])
			course.classes.set(classes)
			students = CustomUser.objects.filter(classes__in=classes, role='STUDENT').distinct()
			course.enrolled_students.set(students)
		return Response({
			'id': str(course.id),
			'code': course.code,
			'name': course.name,
			'lecturer_id': str(course.lecturer_id),
			'lecturer_department': {
				'id': str(course.lecturer.department_id),
				'code': course.lecturer.department.code,
				'name': course.lecturer.department.name,
			} if course.lecturer.department else None,
			'is_active': course.is_active,
			'classes': [
				{
					'id': str(cls.id),
					'name': cls.name,
					'option': cls.option.code,
					'department': cls.option.department.code,
				}
				for cls in course.classes.select_related('option__department').all()
			],
		})

	def delete(self, request, course_id):
		course = get_object_or_404(Course, id=course_id)
		course.delete()
		return Response(status=status.HTTP_204_NO_CONTENT)


class StartSessionView(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def post(self, request):
		serializer = SessionCreateSerializer(data=request.data)
		serializer.is_valid(raise_exception=True)
		data = serializer.validated_data

		# Verify admin owns the course/session creation flow and can attach the session to the chosen course
		course = Course.objects.select_related('lecturer').get(id=data['course_id'])
		if not request.user.is_authenticated:
			return Response({'detail': 'Authentication required.'}, status=403)
		if course.lecturer is None:
			return Response({'detail': 'Course has no assigned lecturer.'}, status=status.HTTP_400_BAD_REQUEST)

		token = str(uuid.uuid4())
		started_at = timezone.now()
		expires_at = started_at + timedelta(minutes=data['duration_minutes'])

		session = SessionModel.objects.create(
			course=course,
			lecturer=course.lecturer,
			qr_token=token,
			checkout_qr_token=None,
			started_at=started_at,
			expires_at=expires_at,
			location_lat=data['location_lat'],
			location_lng=data['location_lng'],
			location_radius_metres=data['location_radius_metres'],
			requires_sign_out=data.get('requires_sign_out', False),
			is_active=True,
		)

		# Generate QR PNG as base64
		img = qrcode.make(token)
		buffer = BytesIO()
		img.save(buffer, format='PNG')
		qr_b64 = base64.b64encode(buffer.getvalue()).decode()

		return Response({
			'session_id': str(session.id),
			'qr_token': token,
			'qr_code': qr_b64,
			'expires_at': expires_at,
			'requires_sign_out': session.requires_sign_out,
		})


def _haversine_metres(lat1, lng1, lat2, lng2):
	from math import asin, cos, radians, sin, sqrt

	radius_earth_metres = 6371000
	lat1_r, lng1_r, lat2_r, lng2_r = map(radians, [lat1, lng1, lat2, lng2])
	dlat = lat2_r - lat1_r
	dlng = lng2_r - lng1_r
	a = sin(dlat / 2) ** 2 + cos(lat1_r) * cos(lat2_r) * sin(dlng / 2) ** 2
	return 2 * radius_earth_metres * asin(sqrt(a))


def _attendance_hash(payload):
	encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
	return hashlib.sha256(encoded).hexdigest()


def _background_anchor(record_id, session_id, student_id_hash, blockchain_hash):
	try:
		record = AttendanceRecord.objects.select_related('student', 'session').get(id=record_id)
		result = anchor_attendance_hash(
			session_id=session_id,
			student_id_hash=student_id_hash,
			record_hash=blockchain_hash,
			attendance_record=record,
		)
		BlockchainLog.objects.filter(attendance_record=record).update(
			status='SUCCESS',
			tx_hash=result.get('tx_hash'),
			block_number=result.get('block_number'),
		)
	except Exception as exc:
		BlockchainLog.objects.filter(attendance_record_id=record_id).update(
			status='FAILED',
			error_message=str(exc),
		)


class SubmitAttendanceView(APIView):
	permission_classes = [IsAuthenticated]

	def post(self, request):
		serializer = SubmitAttendanceSerializer(data=request.data)
		serializer.is_valid(raise_exception=True)
		data = serializer.validated_data

		now = timezone.now()
		session = SessionModel.objects.select_related('course').filter(qr_token=data['qr_token']).first()
		is_checkout_scan = False
		if not session:
			session = SessionModel.objects.select_related('course').filter(checkout_qr_token=data['qr_token']).first()
			is_checkout_scan = bool(session)

		if not session:
			return Response({'detail': 'Invalid session token.'}, status=status.HTTP_404_NOT_FOUND)

		if session.location_lat is None or session.location_lng is None:
			return Response({'detail': 'Session location has not been set yet.'}, status=status.HTTP_400_BAD_REQUEST)

		if not _student_belongs_to_course(session.course, request.user):
			return Response({'detail': 'Student is not enrolled in this course.'}, status=status.HTTP_403_FORBIDDEN)

		if is_checkout_scan:
			if not session.requires_sign_out or not session.checkout_qr_token:
				return Response({'detail': 'Second scan is not enabled for this session.'}, status=status.HTTP_400_BAD_REQUEST)
		elif not session.is_active or now > session.expires_at:
			return Response({'detail': 'Session has expired.'}, status=status.HTTP_400_BAD_REQUEST)

		existing_fingerprint = getattr(request.user, 'device_fingerprint', None)
		if existing_fingerprint and existing_fingerprint != data['device_fingerprint']:
			return Response({'detail': 'Device fingerprint does not match this account.'}, status=status.HTTP_403_FORBIDDEN)

		distance_metres = _haversine_metres(
			session.location_lat,
			session.location_lng,
			data['location_lat'],
			data['location_lng'],
		)
		if distance_metres > session.location_radius_metres:
			return Response({'detail': 'You are outside the allowed location radius.'}, status=status.HTTP_403_FORBIDDEN)

		existing_record = AttendanceRecord.objects.filter(student=request.user, session=session).first()
		if is_checkout_scan:
			if not existing_record:
				return Response({'detail': 'Check-in is required before sign-out.'}, status=status.HTTP_400_BAD_REQUEST)
			if existing_record.signed_out_at:
				return Response({'detail': 'Second scan already submitted for this session.'}, status=status.HTTP_409_CONFLICT)
		elif existing_record:
			return Response({'detail': 'Attendance already submitted for this session.'}, status=status.HTTP_409_CONFLICT)

		student_id_hash = hashlib.sha256(f'student:{request.user.id}'.encode('utf-8')).hexdigest()
		blockchain_payload = {
			'session_id': str(session.id),
			'student_id_hash': student_id_hash,
			'course_id': str(session.course_id),
			'student_id': str(request.user.id),
			'location_lat': data['location_lat'],
			'location_lng': data['location_lng'],
			'device_fingerprint': data['device_fingerprint'],
			'submitted_at': now.isoformat(),
		}
		blockchain_hash = _attendance_hash(blockchain_payload)

		try:
			with transaction.atomic():
				if is_checkout_scan:
					record = existing_record
					record.signed_out_at = now
					record.save(update_fields=['signed_out_at'])
				else:
					record = AttendanceRecord.objects.create(
						student=request.user,
						session=session,
						course=session.course,
						device_fingerprint=data['device_fingerprint'],
						location_lat=data['location_lat'],
						location_lng=data['location_lng'],
						blockchain_hash=blockchain_hash,
					)
					BlockchainLog.objects.create(attendance_record=record, status='PENDING')
					if not existing_fingerprint:
						request.user.device_fingerprint = data['device_fingerprint']
						request.user.save(update_fields=['device_fingerprint'])
					transaction.on_commit(
						lambda: threading.Thread(
							target=_background_anchor,
							args=(str(record.id), str(session.id), student_id_hash, blockchain_hash),
							daemon=True,
						).start()
					)
		except IntegrityError:
			return Response({'detail': 'Attendance already submitted for this session.'}, status=status.HTTP_409_CONFLICT)

		return Response(
			{
				'detail': 'Second scan recorded successfully.' if is_checkout_scan else 'Attendance submitted successfully.',
				'attendance_id': str(record.id),
				'blockchain_hash': blockchain_hash,
				'blockchain_status': 'PENDING',
				'scan_type': 'CHECKOUT' if is_checkout_scan else 'CHECKIN',
				'signed_out_at': record.signed_out_at.isoformat() if getattr(record, 'signed_out_at', None) else None,
			},
			status=status.HTTP_200_OK if is_checkout_scan else status.HTTP_201_CREATED,
		)


def attendance_test_page(request):
	return redirect('/static/attendance_submit.html')


def session_detail_view(request, session_id):
	"""Render a simple page for viewing a session's attendance (fetches JSON client-side)."""
	# permission check: let the API endpoint enforce stricter rules; here ensure user is authenticated
	if not request.user.is_authenticated:
		from django.contrib.auth.views import redirect_to_login
		return redirect_to_login(request.get_full_path())
	# render template and let client-side JS fetch the attendance JSON
	return render(request, 'attendance/session_detail.html', {'session_id': str(session_id)})


class AcademicDepartmentListCreate(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request):
		deps = AcademicDepartment.objects.all().values('id', 'code', 'name')
		return Response(list(deps))

	def post(self, request):
		ser = AcademicDepartmentSerializer(data=request.data)
		ser.is_valid(raise_exception=True)
		dep = ser.save()
		return Response({'id': str(dep.id), 'code': dep.code, 'name': dep.name}, status=status.HTTP_201_CREATED)


class AcademicDepartmentDetail(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request, department_id):
		dep = get_object_or_404(AcademicDepartment, id=department_id)
		return Response({'id': str(dep.id), 'code': dep.code, 'name': dep.name})

	def patch(self, request, department_id):
		dep = get_object_or_404(AcademicDepartment, id=department_id)
		dep.code = request.data.get('code', dep.code)
		dep.name = request.data.get('name', dep.name)
		dep.save()
		return Response({'id': str(dep.id), 'code': dep.code, 'name': dep.name})

	def delete(self, request, department_id):
		dep = get_object_or_404(AcademicDepartment, id=department_id)
		dep.delete()
		return Response(status=status.HTTP_204_NO_CONTENT)


class ProgramOptionListCreate(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request):
		opts = ProgramOption.objects.select_related('department').all().values('id', 'code', 'name', 'department')
		return Response(list(opts))

	def post(self, request):
		ser = ProgramOptionSerializer(data=request.data)
		ser.is_valid(raise_exception=True)
		opt = ser.save()
		return Response({'id': str(opt.id), 'code': opt.code, 'name': opt.name, 'department': str(opt.department_id)}, status=status.HTTP_201_CREATED)


class ProgramOptionDetail(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request, option_id):
		opt = get_object_or_404(ProgramOption, id=option_id)
		return Response({'id': str(opt.id), 'code': opt.code, 'name': opt.name, 'department': str(opt.department_id)})

	def patch(self, request, option_id):
		opt = get_object_or_404(ProgramOption, id=option_id)
		opt.department_id = request.data.get('department', opt.department_id)
		opt.code = request.data.get('code', opt.code)
		opt.name = request.data.get('name', opt.name)
		opt.save()
		return Response({'id': str(opt.id), 'code': opt.code, 'name': opt.name, 'department': str(opt.department_id)})

	def delete(self, request, option_id):
		opt = get_object_or_404(ProgramOption, id=option_id)
		opt.delete()
		return Response(status=status.HTTP_204_NO_CONTENT)


class AcademicClassListCreate(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request):
		classes = AcademicClass.objects.select_related('option__department').prefetch_related('students').all()
		out = []
		for c in classes:
			out.append({
				'id': str(c.id),
				'name': c.name,
				'option': c.option.name,
				'option_id': str(c.option_id),
				'department': c.option.department.code,
				'department_id': str(c.option.department_id),
				'student_count': c.students.count(),
				'course_count': Course.objects.filter(Q(classes=c) | Q(schedules__academic_class=c)).distinct().count(),
			})
		return Response(out)

	def post(self, request):
		ser = AcademicClassSerializer(data=request.data)
		ser.is_valid(raise_exception=True)
		cls = ser.save()
		return Response({'id': str(cls.id), 'name': cls.name}, status=status.HTTP_201_CREATED)


class AcademicClassDetail(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request, class_id):
		cls = get_object_or_404(AcademicClass, id=class_id)
		return Response({'id': str(cls.id), 'name': cls.name, 'option': str(cls.option_id)})

	def patch(self, request, class_id):
		cls = get_object_or_404(AcademicClass, id=class_id)
		cls.option_id = request.data.get('option', cls.option_id)
		cls.name = request.data.get('name', cls.name)
		cls.save()
		return Response({'id': str(cls.id), 'name': cls.name, 'option': str(cls.option_id)})

	def delete(self, request, class_id):
		cls = get_object_or_404(AcademicClass, id=class_id)
		cls.delete()
		return Response(status=status.HTTP_204_NO_CONTENT)


class CourseAssignClassesView(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def post(self, request):
		ser = CourseAssignClassesSerializer(data=request.data)
		ser.is_valid(raise_exception=True)
		course = Course.objects.get(id=ser.validated_data['course_id'])
		class_ids = ser.validated_data['class_ids']
		if not course.lecturer.department_id:
			return Response({'detail': 'Course lecturer must be assigned to a department first.'}, status=status.HTTP_400_BAD_REQUEST)
		classes = AcademicClass.objects.select_related('option__department').filter(id__in=class_ids)
		if classes.count() != len(set(class_ids)):
			return Response({'detail': 'One or more classes were not found.'}, status=status.HTTP_400_BAD_REQUEST)
		if classes.filter(option__department_id=course.lecturer.department_id).count() != classes.count():
			return Response({'detail': 'Course classes must belong to the lecturer department.'}, status=status.HTTP_400_BAD_REQUEST)
		course.classes.set(classes)
		# Optionally sync enrolled students from those classes
		students = CustomUser.objects.filter(classes__in=classes, role='STUDENT').distinct()
		course.enrolled_students.set(students)
		return Response({'detail': 'Classes assigned to course', 'course_id': str(course.id)}, status=status.HTTP_200_OK)


class AdminAnchorsListView(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request):
		# list anchors that are not successful for admin to inspect
		logs = BlockchainLog.objects.select_related('attendance_record__student', 'attendance_record__session__course').filter(status__in=['PENDING', 'FAILED']).order_by('-id')[:200]
		out = []
		for l in logs:
			rec = l.attendance_record
			out.append({
				'log_id': str(l.id),
				'attendance_id': str(rec.id),
				'student_username': rec.student.username if rec.student else None,
				'session_id': str(rec.session_id) if rec.session_id else None,
				'course_code': rec.course.code if rec.course else None,
				'status': l.status,
				'tx_hash': l.tx_hash,
				'error_message': l.error_message,
				'created_at': l.created_at.isoformat() if hasattr(l, 'created_at') else None,
			})
		return Response(out)


class CourseExplorerAPI(APIView):
	"""Explorer API: list courses filtered by department/option/class with session/attendance info."""
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request):
		dept = request.query_params.get('department')
		option = request.query_params.get('option')
		klass = request.query_params.get('class')

		qs = Course.objects.all()
		if klass:
			qs = qs.filter(Q(classes__id=klass) | Q(schedules__academic_class_id=klass))
		elif option:
			qs = qs.filter(Q(classes__option_id=option) | Q(schedules__academic_class__option_id=option))
		elif dept:
			qs = qs.filter(Q(classes__option__department_id=dept) | Q(schedules__academic_class__option__department_id=dept))

		qs = qs.distinct().select_related('lecturer').prefetch_related('classes__option__department', 'schedules__academic_class__option__department')[:200]
		out = []
		for c in qs:
			effective_classes = _effective_course_classes(c)
			# last session
			last_sess = c.sessions.order_by('-started_at').first()
			last = None
			if last_sess:
				total = AttendanceRecord.objects.filter(session=last_sess).count()
				verified = AttendanceRecord.objects.filter(session=last_sess, is_verified=True).count()
				pending = BlockchainLog.objects.filter(attendance_record__session=last_sess, status='PENDING').count()
				last = {
					'id': str(last_sess.id),
					'started_at': last_sess.started_at.isoformat() if last_sess.started_at else None,
					'expires_at': last_sess.expires_at.isoformat() if last_sess.expires_at else None,
					'is_active': last_sess.is_active,
					'attendance_count': total,
					'verified_count': verified,
					'pending_anchors': pending,
				}

			out.append({
				'id': str(c.id),
				'code': c.code,
				'name': c.name,
				'lecturer': {'id': str(c.lecturer_id), 'username': c.lecturer.username if c.lecturer else None, 'full_name': c.lecturer.get_full_name() if c.lecturer else None},
				'classes': [{'id': str(cl.id), 'name': cl.name, 'option': cl.option.name, 'department': cl.option.department.code} for cl in effective_classes],
				'last_session': last,
			})
		return Response(out)


class CourseSessionsByCourseView(APIView):
	"""Return recent sessions for a given course with attendance counts."""
	permission_classes = [IsAuthenticated]

	def get(self, request, course_id):
		course = get_object_or_404(Course, id=course_id)
		# Lecturer/admin may manage; enrolled or class-assigned students may view.
		is_manager = course.lecturer_id == request.user.id or getattr(request.user, 'role', '') == 'ADMIN'
		is_student_member = getattr(request.user, 'role', '') == 'STUDENT' and _student_belongs_to_course(course, request.user)
		if not (is_manager or is_student_member):
			return Response({'detail': 'Forbidden.'}, status=status.HTTP_403_FORBIDDEN)

		now = timezone.now()
		sessions = list(course.sessions.all())

		def sort_key(session):
			if session.started_at and session.started_at > now:
				return (0, session.started_at, session.expires_at or session.started_at)
			if session.is_active and session.expires_at and session.expires_at >= now:
				return (1, session.expires_at, session.started_at or session.expires_at)
			return (2, session.started_at or now, session.expires_at or now)

		sessions = sorted(sessions, key=sort_key)[:50]
		out = []
		for s in sessions:
			total = AttendanceRecord.objects.filter(session=s).count()
			verified = AttendanceRecord.objects.filter(session=s, is_verified=True).count()
			if s.started_at and s.started_at > now:
				status = 'upcoming'
				status_label = 'Upcoming'
				status_class = 'warning'
				time_label = f"Starts {timezone.localtime(s.started_at).strftime('%Y-%m-%d %H:%M')}"
			elif s.is_active and s.expires_at and s.expires_at >= now:
				status = 'active'
				status_label = 'Active'
				status_class = 'success'
				start_text = timezone.localtime(s.started_at).strftime('%Y-%m-%d %H:%M') if s.started_at else 'unknown'
				end_text = timezone.localtime(s.expires_at).strftime('%Y-%m-%d %H:%M') if s.expires_at else 'unknown'
				time_label = f"{start_text} to {end_text}"
			elif s.closed_at or (s.expires_at and s.expires_at < now):
				status = 'closed'
				status_label = 'Closed'
				status_class = 'secondary'
				time_label = f"Started {timezone.localtime(s.started_at).strftime('%Y-%m-%d %H:%M')}" if s.started_at else 'Closed session'
			else:
				status = 'unknown'
				status_label = 'Unknown'
				status_class = 'dark'
				time_label = timezone.localtime(s.started_at).strftime('%Y-%m-%d %H:%M') if s.started_at else '-'
			can_open = is_manager and status in {'upcoming', 'unknown'}
			out.append({
				'id': str(s.id),
				'started_at': s.started_at.isoformat() if s.started_at else None,
				'expires_at': s.expires_at.isoformat() if s.expires_at else None,
				'closed_at': s.closed_at.isoformat() if s.closed_at else None,
				'is_active': s.is_active,
				'status': status,
				'status_label': status_label,
				'status_class': status_class,
				'time_label': time_label,
				'attendance_count': total,
				'verified_count': verified,
				'can_open': can_open,
				'can_view_attendance': is_manager,
			})
		summary = {
			'total_sessions': len(out),
			'upcoming_sessions': sum(1 for item in out if item['status'] == 'upcoming'),
			'active_sessions': sum(1 for item in out if item['status'] == 'active'),
			'attendance_count': sum(item['attendance_count'] for item in out),
			'verified_count': sum(item['verified_count'] for item in out),
		}
		return Response({
			'course_id': str(course.id),
			'course_code': course.code,
			'course_name': course.name,
			'user_role': getattr(request.user, 'role', ''),
			'summary': summary,
			'sessions': out,
		})


def course_detail_view(request, course_id):
	if not request.user.is_authenticated:
		from django.contrib.auth.views import redirect_to_login
		return redirect_to_login(request.get_full_path())
	return render(request, 'attendance/course_detail.html', {'course_id': str(course_id)})


class CourseSessionsAPI(APIView):
	"""Return sessions and basic attendance for a given course."""
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request, course_id):
		try:
			course = Course.objects.get(id=course_id)
		except Course.DoesNotExist:
			return Response({'detail': 'Course not found'}, status=404)

		now = timezone.now()
		sessions = course.sessions.select_related('lecturer').order_by('started_at')[:50]
		out = []
		groups = {'upcoming': [], 'active': [], 'completed': [], 'expired': []}
		totals = {'attendance_count': 0, 'verified_count': 0, 'pending_count': 0}
		for s in sessions:
			total = AttendanceRecord.objects.filter(session=s).count()
			verified = AttendanceRecord.objects.filter(session=s, is_verified=True).count()
			pending = BlockchainLog.objects.filter(attendance_record__session=s, status='PENDING').count()
			attendance_preview = list(
				AttendanceRecord.objects.filter(session=s).select_related('student').order_by('-submitted_at')[:10].values(
					'id', 'student__username', 'submitted_at', 'is_verified'
				)
			)
			if s.started_at and s.started_at > now:
				status = 'upcoming'
			elif s.is_active and s.expires_at and s.expires_at >= now:
				status = 'active'
			elif s.closed_at or (s.expires_at and s.expires_at < now):
				status = 'completed'
			else:
				status = 'expired'
			groups[status].append({
				'id': str(s.id),
				'started_at': s.started_at.isoformat() if s.started_at else None,
				'expires_at': s.expires_at.isoformat() if s.expires_at else None,
				'closed_at': s.closed_at.isoformat() if s.closed_at else None,
				'is_active': s.is_active,
				'status': status,
				'attendance_count': total,
				'verified_count': verified,
				'pending_anchors': pending,
				'attendance_preview': attendance_preview,
			})
			totals['attendance_count'] += total
			totals['verified_count'] += verified
			totals['pending_count'] += pending
			out.append({
				'id': str(s.id),
				'started_at': s.started_at.isoformat() if s.started_at else None,
				'expires_at': s.expires_at.isoformat() if s.expires_at else None,
				'closed_at': s.closed_at.isoformat() if s.closed_at else None,
				'is_active': s.is_active,
				'status': status,
				'attendance_count': total,
				'verified_count': verified,
				'pending_anchors': pending,
				'attendance_preview': attendance_preview,
			})
		summary = {
			'total_sessions': len(out),
			'upcoming_sessions': len(groups['upcoming']),
			'active_sessions': len(groups['active']),
			'completed_sessions': len(groups['completed']),
			'expired_sessions': len(groups['expired']),
			'attendance_count': totals['attendance_count'],
			'verified_count': totals['verified_count'],
			'pending_count': totals['pending_count'],
		}
		return Response({
			'course': {
				'id': str(course.id),
				'code': course.code,
				'name': course.name,
				'description': course.description,
				'lecturer_username': course.lecturer.username if course.lecturer else None,
				'lecturer_full_name': course.lecturer.get_full_name() if course.lecturer else None,
				'classes': [{'id': str(cl.id), 'name': cl.name, 'option': cl.option.code, 'department': cl.option.department.code} for cl in _effective_course_classes(course)],
				'enrolled_students_count': course.enrolled_students.count(),
			},
			'summary': summary,
			'groups': groups,
			'sessions': out,
		})


class AdminAnchorsMetricsView(APIView):
	permission_classes = [IsAuthenticated, IsAdmin]

	def get(self, request):
		from django.db.models import Count
		total = BlockchainLog.objects.count()
		pending = BlockchainLog.objects.filter(status='PENDING').count()
		failed = BlockchainLog.objects.filter(status='FAILED').count()
		success = BlockchainLog.objects.filter(status='SUCCESS').count()

		# simple per-day counts for the last 7 days if created_at is available
		# fall back to empty if field missing
		try:
			from django.db.models.functions import TruncDate
			per_day_qs = (
				BlockchainLog.objects.annotate(day=TruncDate('created_at'))
				.values('day')
				.annotate(total=Count('id'))
				.order_by('-day')[:7]
			)
			per_day = [{ 'day': r['day'].isoformat(), 'total': r['total'] } for r in per_day_qs]
		except Exception:
			per_day = []

		return Response({'total': total, 'pending': pending, 'failed': failed, 'success': success, 'per_day': per_day})
