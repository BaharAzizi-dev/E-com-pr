import os

from django.db import migrations

# Phase 4 step 4: schema.sql has always declared mock_gateway.mock_transaction
# but no migration ever created it, so the table was missing from every
# database Django built (including the test database). This mirrors
# core.0002_create_demo_inbox: a real migration, mock mode only, idempotent
# CREATE TABLE IF NOT EXISTS with exactly the DDL from core/sql/schema.sql.

_MOCK_DDL = (
    'CREATE TABLE IF NOT EXISTS mock_gateway.mock_transaction ('
    'authority      text PRIMARY KEY, '
    'order_ref      text   NOT NULL, '
    'amount         bigint NOT NULL CHECK (amount > 0), '
    'callback_url   text   NOT NULL, '
    "scenario       text   NOT NULL DEFAULT 'S1', "
    "status         text   NOT NULL DEFAULT 'created' "
    "CHECK (status IN ('created','paid','failed','cancelled','abandoned')), "
    'ref_id         text   UNIQUE, '
    'fee            bigint CHECK (fee >= 0), '
    'verify_count   integer NOT NULL DEFAULT 0, '
    "refund_status  text   CHECK (refund_status IN ('pending','success','failed')), "
    'refund_ref     text, '
    'created_at     timestamptz NOT NULL DEFAULT now(), '
    'paid_at        timestamptz, '
    'refunded_at    timestamptz)'
)


def create_mock_gateway(apps, schema_editor):
    if os.getenv('PAYMENT_MODE', 'mock').lower() != 'mock':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute('CREATE SCHEMA IF NOT EXISTS mock_gateway')
        cur.execute(_MOCK_DDL)


def drop_mock_gateway(apps, schema_editor):
    if os.getenv('PAYMENT_MODE', 'mock').lower() != 'mock':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute('DROP TABLE IF EXISTS mock_gateway.mock_transaction')
        cur.execute('DROP SCHEMA IF EXISTS mock_gateway')


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0002_create_demo_inbox'),
    ]

    operations = [  # noqa: RUF012
        migrations.RunPython(create_mock_gateway, drop_mock_gateway),
    ]
