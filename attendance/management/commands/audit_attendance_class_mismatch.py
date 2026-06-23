from django.core.management.base import BaseCommand
from django.utils import timezone
from attendance.models import AttendanceRecord


class Command(BaseCommand):
    help = 'Find AttendanceRecord entries where session.academic_class is set but student is not a member of that class.'

    def add_arguments(self, parser):
        parser.add_argument('--delete', action='store_true', help='Delete matching attendance records (irreversible).')
        parser.add_argument('--limit', type=int, default=0, help='Limit number of records to show/delete (0 = no limit)')

    def handle(self, *args, **options):
        delete = options.get('delete', False)
        limit = options.get('limit', 0) or None

        qs = AttendanceRecord.objects.select_related('session__academic_class', 'student')
        qs = qs.filter(session__academic_class__isnull=False)

        mismatches = []
        count = 0
        for rec in qs.iterator():
            count += 1
            ac = rec.session.academic_class
            if not ac:
                continue
            # if student not in class
            if not ac.students.filter(id=rec.student_id).exists():
                mismatches.append(rec)
                if limit and len(mismatches) >= limit:
                    break

        self.stdout.write(f'Found {len(mismatches)} mismatched attendance records (scanned {count} records with academic_class set).')
        if not mismatches:
            return

        for r in mismatches:
            self.stdout.write(f'- id={r.id} student={r.student.username} student_id={r.student_id} session={r.session_id} session_class={r.session.academic_class.id if r.session.academic_class else None}')

        if delete:
            self.stdout.write('Deleting mismatched records...')
            ids = [r.id for r in mismatches]
            AttendanceRecord.objects.filter(id__in=ids).delete()
            self.stdout.write('Deleted.')
        else:
            self.stdout.write('Run with --delete to remove these records (irreversible).')
