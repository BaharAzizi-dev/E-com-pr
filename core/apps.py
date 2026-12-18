from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        # Architecture §11.3: fail startup, not the first payment request.
        from core import checks  # noqa: F401  (register system checks)
        from core.startup import (
            log_payout_encryption_warning,
            validate_live_payment_mode,
        )

        validate_live_payment_mode()
        log_payout_encryption_warning()
