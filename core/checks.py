"""Django system checks for core configuration."""
from django.core.checks import Warning, register

from wallet.crypto import KEY_ENV, encryption_key_status


@register
def payout_encryption_key_check(app_configs, **kwargs):
    status = encryption_key_status()
    if status == 'ok':
        return []
    return [
        Warning(
            f'{KEY_ENV} is {status}; seller payout details cannot be encrypted '
            'or decrypted until a valid Fernet key is configured.',
            hint=f'Set {KEY_ENV} in the environment (see .env.example for a placeholder only).',
            id='core.W001',
        )
    ]
