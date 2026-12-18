"""Small template context shared by every page."""
from django.conf import settings

from accounts.mixins import get_user_roles


def user_roles(request):
    """Expose the signed-in user's active roles to templates without queries in HTML."""
    demo_mode = str(getattr(settings, 'PAYMENT_MODE', 'mock')).lower() == 'mock'
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {'user_roles': [], 'demo_mode': demo_mode}
    return {'user_roles': get_user_roles(request.user.id), 'demo_mode': demo_mode}
