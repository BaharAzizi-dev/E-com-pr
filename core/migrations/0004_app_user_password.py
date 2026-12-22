from django.db import migrations, models


def add_password_column(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute('ALTER TABLE app_user ADD COLUMN IF NOT EXISTS password text')


def remove_password_column(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        cur.execute('ALTER TABLE app_user DROP COLUMN IF EXISTS password')


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0003_create_demo_setting'),
    ]

    operations = [  # noqa: RUF012
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(add_password_column, remove_password_column),
            ],
            state_operations=[
                migrations.AddField(
                    model_name='user',
                    name='password',
                    field=models.CharField(blank=True, max_length=128, null=True),
                ),
            ],
        ),
    ]
