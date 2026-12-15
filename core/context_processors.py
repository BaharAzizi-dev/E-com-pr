"""Small template context shared by every page."""
from accounts.mixins import get_user_roles


def user_roles(request):
    """Expose the signed-in user's active roles to templates without queries in HTML."""
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {'user_roles': []}
    return {'user_roles': get_user_roles(request.user.id)}
