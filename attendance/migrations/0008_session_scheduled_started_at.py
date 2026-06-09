# Generated Django migration for scheduled_started_at field
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0007_session_is_anchored_alter_session_expires_at_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='session',
            name='scheduled_started_at',
            field=models.DateTimeField(blank=True, help_text='Scheduled start time for the attendance session', null=True),
        ),
        migrations.AlterField(
            model_name='session',
            name='started_at',
            field=models.DateTimeField(blank=True, help_text='Actual start time when session was opened/anchored', null=True),
        ),
        migrations.AlterField(
            model_name='session',
            name='expires_at',
            field=models.DateTimeField(blank=True, help_text='Scheduled expiration time for the session', null=True),
        ),
    ]