from django.test import TestCase
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from attendance.models import Course, Session as SessionModel, AttendanceRecord, BlockchainLog
from unittest.mock import patch
from django.utils import timezone
import hashlib
import uuid


class AnchorRetryTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_user(username='admin', password='pass', role='ADMIN')
        self.lect = User.objects.create_user(username='lect', password='pass', role='LECTURER')
        self.student = User.objects.create_user(username='stu', password='pass', role='STUDENT')

        self.course = Course.objects.create(code='T1', name='Test Course', lecturer=self.lect)
        self.course.enrolled_students.add(self.student)

        self.session = SessionModel.objects.create(
            course=self.course,
            lecturer=self.lect,
            qr_token=str(uuid.uuid4()),
            scheduled_started_at=timezone.now(),
            started_at=timezone.now(),
            expires_at=timezone.now() + timezone.timedelta(minutes=30),
            is_anchored=True,
            location_lat=0.0,
            location_lng=0.0,
            location_radius_metres=100,
        )

        # create attendance record and a FAILED blockchain log
        student_hash = hashlib.sha256(f'student:{self.student.id}'.encode()).hexdigest()
        blockchain_payload = {'session_id': str(self.session.id), 'student_id_hash': student_hash, 'course_id': str(self.course.id)}
        blockchain_hash = hashlib.sha256(str(blockchain_payload).encode()).hexdigest()

        self.record = AttendanceRecord.objects.create(
            student=self.student,
            session=self.session,
            course=self.course,
            device_fingerprint='fp1',
            location_lat=0.0,
            location_lng=0.0,
            blockchain_hash=blockchain_hash,
        )
        BlockchainLog.objects.create(attendance_record=self.record, status='FAILED', error_message='simulated')

        self.client = APIClient()

    def test_retry_by_lecturer_triggers_anchor(self):
        self.client.force_authenticate(user=self.lect)
        # make on_commit execute immediately and stub the background anchor to mark success
        with patch('django.db.transaction.on_commit', side_effect=lambda f: f()), patch('attendance.views._background_anchor') as mock_anchor, patch('threading.Thread.start', new=lambda self: self._target(*self._args)):
            def anchor_side_effect(record_id, session_id, student_id_hash, blockchain_hash):
                BlockchainLog.objects.filter(attendance_record_id=record_id).update(status='SUCCESS', tx_hash='0xabc', block_number=1)

            mock_anchor.side_effect = anchor_side_effect

            resp = self.client.post(f'/api/sessions/anchor/retry/{self.record.id}/')
            self.assertEqual(resp.status_code, 200)
            log = BlockchainLog.objects.get(attendance_record=self.record)
            self.assertEqual(log.status, 'SUCCESS')
            self.assertEqual(log.tx_hash, '0xabc')

    def test_retry_forbidden_for_student(self):
        self.client.force_authenticate(user=self.student)
        resp = self.client.post(f'/api/sessions/anchor/retry/{self.record.id}/')
        self.assertEqual(resp.status_code, 403)
