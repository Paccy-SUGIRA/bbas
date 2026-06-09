from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.db import transaction
from attendance.models import CourseSchedule, Session
from datetime import datetime, date, time, timedelta
import uuid


class Command(BaseCommand):
    help = 'Generate Session occurrences from CourseSchedule slots for a date range'

    def add_arguments(self, parser):
        parser.add_argument('--from', dest='from_date', required=True, help='Start date (YYYY-MM-DD)')
        parser.add_argument('--to', dest='to_date', required=True, help='End date (YYYY-MM-DD)')
        parser.add_argument('--dry-run', action='store_true', help='Do not save sessions, just report')

    def handle(self, *args, **options):
        try:
            start = datetime.fromisoformat(options['from_date']).date()
            end = datetime.fromisoformat(options['to_date']).date()
        except Exception as e:
            raise CommandError('Invalid date format; use YYYY-MM-DD')

        if start > end:
            raise CommandError('`from` must be before or equal to `to`')

        schedules = CourseSchedule.objects.all()
        self.stdout.write(f'Found {schedules.count()} timetable slots. Generating sessions from {start} to {end}')

        created = 0
        for single in (start + timedelta(n) for n in range((end - start).days + 1)):
            for slot in schedules:
                # determine whether slot applies on this date
                applies = False
                if slot.date:
                    applies = (slot.date == single)
                elif slot.weekday is not None:
                    applies = (slot.weekday == single.weekday())

                if not applies:
                    continue

                # compute session timestamps using timezone.localtime now's zone
                tz = timezone.get_current_timezone()
                started_at = datetime.combine(single, slot.start_time)
                expires_at = datetime.combine(single, slot.end_time)
                # ensure timezone-aware
                started_at = tz.localize(started_at) if getattr(tz, 'localize', None) else started_at.replace(tzinfo=tz)
                expires_at = tz.localize(expires_at) if getattr(tz, 'localize', None) else expires_at.replace(tzinfo=tz)

                # create session token
                token = str(uuid.uuid4())

                # create or skip if session with same course and start exists
                exists = Session.objects.filter(course=slot.course, started_at=started_at).exists()
                if exists:
                    self.stdout.write(f'Skipping existing session for {slot.course.code} at {started_at}')
                    continue

                self.stdout.write(f'Creating session for {slot.course.code} at {started_at} (lecturer={slot.lecturer})')
                if not options['dry_run']:
                    with transaction.atomic():
                        Session.objects.create(
                            course=slot.course,
                            lecturer=slot.lecturer,
                            qr_token=token,
                            started_at=started_at,
                            expires_at=expires_at,
                            location_lat=None,
                            location_lng=None,
                            location_radius_metres=slot.location_radius_metres or 100,
                            academic_class=slot.academic_class,
                            requires_sign_out=True,
                            is_active=False,
                        )
                    created += 1

        self.stdout.write(self.style.SUCCESS(f'Done. Sessions created: {created}'))