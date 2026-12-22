from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [  # noqa: RUF012
        ('core', '0004_app_user_password'),
    ]

    operations = [  # noqa: RUF012
        migrations.RunSQL(
            sql=(
                'CREATE TABLE IF NOT EXISTS password_reset_token (\n'
                '    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,\n'
                '    user_id      bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,\n'
                '    token_hash   text   NOT NULL UNIQUE,\n'
                '    created_at   timestamptz NOT NULL DEFAULT now(),\n'
                '    expires_at   timestamptz NOT NULL,\n'
                '    consumed_at  timestamptz,\n'
                '    issued_by_id bigint REFERENCES app_user(id) ON DELETE SET NULL\n'
                ')'
            ),
            reverse_sql='DROP TABLE IF EXISTS password_reset_token',
        ),
    ]
