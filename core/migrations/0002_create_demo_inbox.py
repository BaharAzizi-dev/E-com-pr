import os

from django.db import migrations


def create_demo(apps, schema_editor):
    if os.getenv('PAYMENT_MODE', 'mock').lower() != 'mock':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute('CREATE SCHEMA IF NOT EXISTS demo')
        cur.execute(
            'CREATE TABLE IF NOT EXISTS demo.dev_inbox ('
            'id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, '
            'phone text NOT NULL, '
            'code text NOT NULL, '
            'created_at timestamptz NOT NULL DEFAULT now())'
        )
        cur.execute('CREATE INDEX IF NOT EXISTS dev_inbox_recent ON demo.dev_inbox (phone, created_at DESC)')


def reverse_demo(apps, schema_editor):
    if os.getenv('PAYMENT_MODE', 'mock').lower() != 'mock':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute('DROP TABLE IF EXISTS demo.dev_inbox')
        cur.execute('DROP SCHEMA IF EXISTS demo')


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0001_initial'),
    ]

    operations = [  # noqa: RUF012
        migrations.RunPython(create_demo, reverse_demo),
    ]