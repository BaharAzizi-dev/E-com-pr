from django.db import migrations, models


def add_store_deleted_at(apps, schema_editor):
    statements = [
        'ALTER TABLE store ADD COLUMN IF NOT EXISTS deleted_at timestamptz',
        'ALTER TABLE store DROP CONSTRAINT IF EXISTS store_status_check',
        (
            "ALTER TABLE store ADD CONSTRAINT store_status_check "
            "CHECK (status IN ('active','inactive','deleted'))"
        ),
        'ALTER TABLE store DROP CONSTRAINT IF EXISTS store_deleted_consistent',
        (
            'ALTER TABLE store ADD CONSTRAINT store_deleted_consistent '
            "CHECK ((status = 'deleted') = (deleted_at IS NOT NULL))"
        ),
    ]
    with schema_editor.connection.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


def remove_store_deleted_at(apps, schema_editor):
    statements = [
        'ALTER TABLE store DROP CONSTRAINT IF EXISTS store_deleted_consistent',
        'ALTER TABLE store DROP CONSTRAINT IF EXISTS store_status_check',
        "UPDATE store SET status = 'inactive' WHERE status = 'deleted'",
        (
            "ALTER TABLE store ADD CONSTRAINT store_status_check "
            "CHECK (status IN ('active','inactive'))"
        ),
        'ALTER TABLE store DROP COLUMN IF EXISTS deleted_at',
    ]
    with schema_editor.connection.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0008_user_telegram_id'),
    ]

    operations = [  # noqa: RUF012
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(add_store_deleted_at, remove_store_deleted_at),
            ],
            state_operations=[
                migrations.AddField(
                    model_name='store',
                    name='deleted_at',
                    field=models.DateTimeField(blank=True, null=True),
                ),
            ],
        ),
    ]
