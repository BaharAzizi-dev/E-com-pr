from django.db import migrations, models


def add_ui_fields(apps, schema_editor):
    statements = [
        "ALTER TABLE store ADD COLUMN IF NOT EXISTS public_room_label varchar(30) NOT NULL DEFAULT ''",
        'ALTER TABLE store ADD COLUMN IF NOT EXISTS show_public_room boolean NOT NULL DEFAULT false',
        'ALTER TABLE store ADD COLUMN IF NOT EXISTS room_consent_prompted boolean NOT NULL DEFAULT false',
        "ALTER TABLE product ADD COLUMN IF NOT EXISTS unit varchar(15) NOT NULL DEFAULT ''",
        "ALTER TABLE product ADD COLUMN IF NOT EXISTS badge varchar(20) NOT NULL DEFAULT ''",
    ]
    with schema_editor.connection.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


def remove_ui_fields(apps, schema_editor):
    statements = [
        'ALTER TABLE store DROP COLUMN IF EXISTS public_room_label',
        'ALTER TABLE store DROP COLUMN IF EXISTS show_public_room',
        'ALTER TABLE store DROP COLUMN IF EXISTS room_consent_prompted',
        'ALTER TABLE product DROP COLUMN IF EXISTS unit',
        'ALTER TABLE product DROP COLUMN IF EXISTS badge',
    ]
    with schema_editor.connection.cursor() as cur:
        for statement in statements:
            cur.execute(statement)


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0005_password_reset_token'),
    ]

    operations = [  # noqa: RUF012
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(add_ui_fields, remove_ui_fields),
            ],
            state_operations=[
                migrations.AddField(
                    model_name='store',
                    name='public_room_label',
                    field=models.CharField(blank=True, default='', max_length=30),
                ),
                migrations.AddField(
                    model_name='store',
                    name='show_public_room',
                    field=models.BooleanField(default=False),
                ),
                migrations.AddField(
                    model_name='store',
                    name='room_consent_prompted',
                    field=models.BooleanField(default=False),
                ),
                migrations.AddField(
                    model_name='product',
                    name='unit',
                    field=models.CharField(blank=True, default='', max_length=15),
                ),
                migrations.AddField(
                    model_name='product',
                    name='badge',
                    field=models.CharField(blank=True, default='', max_length=20),
                ),
            ],
        ),
    ]
