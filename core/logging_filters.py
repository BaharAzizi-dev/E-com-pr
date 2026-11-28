import json
import logging
import re

from core.request_context import get_request_id

_SECRET_PATTERNS = [
    re.compile(r'\b09\d{9}\b'),          # Iranian mobile numbers (OTPs context)
    re.compile(r'\b\d{16}\b'),            # card numbers
    # An OTP/code should never be logged, but redact the common shapes too.
    re.compile(r'\b(?:otp|code|passcode)\s*[=:]\s*\d{4,8}\b', re.IGNORECASE),
]


class RedactSecretsFilter(logging.Filter):
    def filter(self, record):
        msg = record.getMessage()
        for pat in _SECRET_PATTERNS:
            msg = pat.sub('***', msg)
        record.msg = msg
        record.args = ()
        return True


class RequestIDFilter(logging.Filter):
    """Attach the current request id (or '-') to every record."""

    def filter(self, record):
        record.request_id = get_request_id() or '-'
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line: structured, grep-friendly, redaction-safe."""

    def format(self, record):
        payload = {
            'time': self.formatTime(record, '%Y-%m-%dT%H:%M:%S%z'),
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
            'request_id': getattr(record, 'request_id', '-'),
        }
        if record.exc_info:
            payload['exception'] = self.formatException(record.exc_info)
        return json.dumps(payload)
