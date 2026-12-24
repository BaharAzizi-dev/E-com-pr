from django.db import migrations


def expand_image_slots(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute('ALTER TABLE product_image DROP CONSTRAINT IF EXISTS product_image_sort_order_check')
        cur.execute(
            'ALTER TABLE product_image ADD CONSTRAINT product_image_sort_order_check '
            'CHECK (sort_order BETWEEN 1 AND 5)'
        )


class Migration(migrations.Migration):

    dependencies = [  # noqa: RUF012
        ('catalog', '0002_persian_categories'),
    ]

    operations = [  # noqa: RUF012
        # No reverse code: shrinking back to 3 slots would fail (or force
        # deleting seller images) whenever a product already has 4 or 5 photos.
        migrations.RunPython(expand_image_slots, migrations.RunPython.noop),
    ]
