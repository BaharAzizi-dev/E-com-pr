from django.utils.deprecation import MiddlewareMixin

from core.request_context import (
    clean_request_id,
    reset_request_id,
    set_request_id,
)


class CSRFMiddlewareFix(MiddlewareMixin):
    pass


class RequestIDMiddleware:
    """Give every request a safe id and expose it on the response (NFR-06).

    An incoming ``X-Request-ID`` is reused when it is short and log-safe, so a
    proxy or test can correlate its logs with ours. Anything else is replaced
    with a fresh id; the value is never used as a database key.
    """

    header = 'HTTP_X_REQUEST_ID'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = clean_request_id(request.META.get(self.header))
        request.request_id = request_id
        token = set_request_id(request_id)
        try:
            response = self.get_response(request)
            response['X-Request-ID'] = request_id
            return response
        finally:
            reset_request_id(token)
