from django.test import TestCase
from django.core.management import call_command
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from attendance.models import Course, Session as SessionModel, AttendanceRecord, BlockchainLog
from django.utils import timezone
from unittest.mock import patch
import hashlib
import uuid


class RetryFailedAnchorsCommandTest(TestCase):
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
        self.log = BlockchainLog.objects.create(attendance_record=self.record, status='FAILED', error_message='sim')

    def test_command_retries_and_updates_log(self):
        # patch the background anchor to mark success
        with patch('attendance.views._background_anchor') as mock_anchor:
            def anchor_side_effect(record_id, session_id, student_id_hash, blockchain_hash):
                BlockchainLog.objects.filter(attendance_record_id=record_id).update(status='SUCCESS', tx_hash='0xcmd', block_number=2)

            mock_anchor.side_effect = anchor_side_effect
            call_command('retry_failed_anchors', '--max=5')
            log = BlockchainLog.objects.get(attendance_record=self.record)
            self.assertEqual(log.status, 'SUCCESS')
            self.assertEqual(log.tx_hash, '0xcmd')
