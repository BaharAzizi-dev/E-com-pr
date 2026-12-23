from django.db import migrations, models


def add_notification_fields(apps, schema_editor):
    statements = [
        "ALTER TABLE notification ADD COLUMN IF NOT EXISTS event_key text",
        "ALTER TABLE notification ADD COLUMN IF NOT EXISTS message text NOT NULL DEFAULT ''",
        "ALTER TABLE notification ADD COLUMN IF NOT EXISTS link text NOT NULL DEFAULT ''",
        (
            "CREATE UNIQUE INDEX IF NOT EXISTS notification_user_event_key_uniq "
            "ON notification (user_id, event_key)"
        ),
    ]
    with schema_editor.connection.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


def remove_notification_fields(apps, schema_editor):
    statements = [
        'DROP INDEX IF EXISTS notification_user_event_key_uniq',
        'ALTER TABLE notification DROP COLUMN IF EXISTS link',
        'ALTER TABLE notification DROP COLUMN IF EXISTS message',
        'ALTER TABLE notification DROP COLUMN IF EXISTS event_key',
    ]
    with schema_editor.connection.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0006_store_product_ui_fields'),
    ]

    operations = [  # noqa: RUF012
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    add_notification_fields, remove_notification_fields
                ),
            ],
            state_operations=[
                migrations.CreateModel(
                    name='Notification',
                    fields=[
                        (
                            'id',
                            models.BigAutoField(
                                auto_created=True,
                                primary_key=True,
                                serialize=False,
                                verbose_name='ID',
                            ),
                        ),
                        ('type', models.CharField(max_length=60)),
                        (
                            'ref_type',
                            models.CharField(
                                blank=True, max_length=50, null=True
                            ),
                        ),
                        ('ref_id', models.BigIntegerField(blank=True, null=True)),
                        ('is_read', models.BooleanField(default=False)),
                        ('created_at', models.DateTimeField()),
                        ('message', models.TextField(blank=True, default='')),
                        ('link', models.TextField(blank=True, default='')),
                        ('event_key', models.TextField(blank=True, null=True)),
                        (
                            'user',
                            models.ForeignKey(
                                db_column='user_id',
                                on_delete=models.deletion.CASCADE,
                                related_name='+',
                                to='core.user',
                            ),
                        ),
                    ],
                    options={
                        'db_table': 'notification',
                        'managed': False,
                        'ordering': ['-created_at', '-id'],
                    },
                ),
            ],
        ),
    ]
