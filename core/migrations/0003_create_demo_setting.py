import os

from django.db import migrations


def create_demo_setting(apps, schema_editor):
    if os.getenv('PAYMENT_MODE', 'mock').lower() != 'mock':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute('CREATE SCHEMA IF NOT EXISTS demo')
        cur.execute(
            'CREATE TABLE IF NOT EXISTS demo.setting ('
            'key text PRIMARY KEY, '
            'value text NOT NULL, '
            'updated_by bigint REFERENCES app_user(id), '
            'updated_at timestamptz NOT NULL DEFAULT now())'
        )


def drop_demo_setting(apps, schema_editor):
    if os.getenv('PAYMENT_MODE', 'mock').lower() != 'mock':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute('DROP TABLE IF EXISTS demo.setting')


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0002_create_demo_inbox'),
        ('payments', '0001_create_mock_gateway'),
    ]

    operations = [  # noqa: RUF012
        migrations.RunPython(create_demo_setting, drop_demo_setting),
    ]
