from django.core.management.base import BaseCommand
from django.db import transaction
from attendance.models import BlockchainLog, AttendanceRecord
from attendance.views import _background_anchor
from django.conf import settings
import hashlib


class Command(BaseCommand):
    help = 'Retry FAILED blockchain anchors for attendance records (safe batch).'

    def add_arguments(self, parser):
        parser.add_argument('--max', type=int, default=getattr(settings, 'ANCHOR_RETRY_BATCH_SIZE', 20), help='Maximum records to retry in one run')

    def handle(self, *args, **options):
        max_items = options.get('max') or 20
        logs = BlockchainLog.objects.filter(status='FAILED').order_by('id')[:max_items]
        if not logs:
            self.stdout.write('No FAILED anchors to retry')
            return

        for log in logs:
            rec = log.attendance_record
            if not rec:
                continue
            # mark pending
            BlockchainLog.objects.filter(id=log.id).update(status='PENDING', tx_hash=None, block_number=None, error_message=None)

            # compute student hash
            student_id_hash = hashlib.sha256(f'student:{rec.student_id}'.encode('utf-8')).hexdigest()

            # call background anchor synchronously to avoid race in management command
            try:
                _background_anchor(str(rec.id), str(rec.session_id), student_id_hash, rec.blockchain_hash)
                self.stdout.write(f'Retried anchor for attendance {rec.id}')
            except Exception as exc:
                self.stderr.write(f'Failed to retry {rec.id}: {exc}')