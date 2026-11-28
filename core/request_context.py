"""Per-request context shared by middleware and logging filters.

A context variable (rather than a thread local) keeps the value correct for
Django's async and sync request handling alike.
"""
import contextvars
import re
import uuid

_request_id = contextvars.ContextVar('request_id', default=None)

_SAFE_REQUEST_ID = re.compile(r'^[A-Za-z0-9._-]{1,64}$')


def new_request_id():
    return uuid.uuid4().hex


def clean_request_id(value):
    """Accept a caller-supplied id only when it is short and log-safe."""
    value = (value or '').strip()
    if _SAFE_REQUEST_ID.match(value):
        return value
    return new_request_id()


def get_request_id():
    return _request_id.get()


def set_request_id(value):
    return _request_id.set(value)


def reset_request_id(token):
    _request_id.reset(token)
