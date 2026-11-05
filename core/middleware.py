import json

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.utils.deprecation import MiddlewareMixin


class CSRFMiddlewareFix(MiddlewareMixin):
    pass
