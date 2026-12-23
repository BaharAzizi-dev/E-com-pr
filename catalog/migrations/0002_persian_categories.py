from django.db import migrations

# Only the four English category names that seed_demo used before the
# 2026-12-24 usability pass are renamed. Any category an admin created is
# left untouched, and this migration creates no rows of its own.
RENAMES = (
    ('Cosmetics', 'آرایشی و بهداشتی'),
    ('Food', 'خوراکی و شیرینی'),
    ('Clothing', 'پوشاک'),
    ('Handmade', 'صنایع دستی'),
)


def forwards(apps, schema_editor):
    Category = apps.get_model('catalog', 'Category')
    for old_name, new_name in RENAMES:
        old = Category.objects.filter(name=old_name).first()
        if old is None:
            continue
        if Category.objects.filter(name=new_name).exclude(pk=old.pk).exists():
            # Do not overwrite a category an admin already named in Persian.
            continue
        old.name = new_name
        old.save(update_fields=['name'])


def backwards(apps, schema_editor):
    Category = apps.get_model('catalog', 'Category')
    for old_name, new_name in RENAMES:
        existing = Category.objects.filter(name=new_name).first()
        if existing is None:
            continue
        if Category.objects.filter(name=old_name).exclude(pk=existing.pk).exists():
            continue
        existing.name = old_name
        existing.save(update_fields=['name'])


class Migration(migrations.Migration):

    dependencies = [  # noqa: RUF012
        ('catalog', '0001_initial'),
        ('core', '0007_notification_in_app_fields'),
    ]

    operations = [  # noqa: RUF012
        migrations.RunPython(forwards, backwards),
    ]
