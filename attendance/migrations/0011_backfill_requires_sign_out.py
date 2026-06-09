from django.db import migrations


def forwards(apps, schema_editor):
    Session = apps.get_model('attendance', 'Session')
    Session.objects.filter(requires_sign_out=False).update(requires_sign_out=True)


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0010_session_academic_class_and_more'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
