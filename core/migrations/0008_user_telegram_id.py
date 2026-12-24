from django.db import migrations, models


def add_telegram_id_column(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute(
            "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS telegram_id text NOT NULL DEFAULT ''"
        )


def remove_telegram_id_column(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute('ALTER TABLE app_user DROP COLUMN IF EXISTS telegram_id')


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0007_notification_in_app_fields'),
    ]

    operations = [  # noqa: RUF012
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(add_telegram_id_column, remove_telegram_id_column),
            ],
            state_operations=[
                migrations.AddField(
                    model_name='user',
                    name='telegram_id',
                    field=models.CharField(blank=True, default='', max_length=64),
                ),
            ],
        ),
    ]
