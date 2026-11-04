import logging
import re

_SECRET_PATTERNS = [
    re.compile(r'\b09\d{9}\b'),          # Iranian mobile numbers (OTPs context)
    re.compile(r'\b\d{16}\b'),            # card numbers
]


class RedactSecretsFilter(logging.Filter):
    def filter(self, record):
        msg = record.getMessage()
        for pat in _SECRET_PATTERNS:
            msg = pat.sub('***', msg)
        record.msg = msg
        record.args = ()
        return True
