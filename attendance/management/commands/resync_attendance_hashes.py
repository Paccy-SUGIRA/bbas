import hashlib
import json

from django.core.management.base import BaseCommand

from attendance.models import AttendanceRecord


def calculate_record_hash(record):
    payload = {
        'session_id': str(record.session.id),
        'student_id_hash': hashlib.sha256(f'student:{record.student.id}'.encode('utf-8')).hexdigest(),
        'course_id': str(record.course.id),
        'student_id': str(record.student.id),
        'location_lat': record.location_lat,
        'location_lng': record.location_lng,
        'device_fingerprint': record.device_fingerprint,
        'submitted_at': record.submitted_at.isoformat(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


class Command(BaseCommand):
    help = 'Resync legacy attendance hashes to current database values.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show records that would be updated without writing changes.')
        parser.add_argument('--limit', type=int, default=0, help='Limit number of records to process. 0 means no limit.')

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        limit = options['limit'] or None

        qs = AttendanceRecord.objects.select_related('student', 'session', 'course').order_by('submitted_at')
        if limit:
            qs = qs[:limit]

        updated = 0
        unchanged = 0
        skipped = 0

        for record in qs.iterator():
            try:
                new_hash = calculate_record_hash(record)
            except Exception as exc:
                skipped += 1
                self.stdout.write(f'SKIP id={record.id} reason={exc}')
                continue

            if record.blockchain_hash == new_hash:
                unchanged += 1
                continue

            updated += 1
            self.stdout.write(f'{"WOULD_UPDATE" if dry_run else "UPDATE"} id={record.id} student={record.student.username} session={record.session_id}')

            if not dry_run:
                record.blockchain_hash = new_hash
                record.save(update_fields=['blockchain_hash'])

        self.stdout.write(
            f'Done. Updated={updated} Unchanged={unchanged} Skipped={skipped} DryRun={dry_run}'
        )
