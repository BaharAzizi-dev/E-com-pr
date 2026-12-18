from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounts'

    def ready(self):
        from django.contrib.auth import user_logged_in
        from django.contrib.auth.models import update_last_login
        try:
            user_logged_in.disconnect(update_last_login)
        except (TypeError, ValueError, RuntimeError) as exc:
            import logging
            logging.getLogger(__name__).debug('disconnect_failed error=%s', exc)
