from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        # Architecture §11.3: fail startup, not the first payment request.
        from core.startup import validate_live_payment_mode

        validate_live_payment_mode()
