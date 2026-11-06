import re

from core.persian import normalize_digits

_ARABIC_TO_PERSIAN = str.maketrans({'ي': 'ی', 'ك': 'ک', 'ى': 'ی', 'ة': 'ه'})


def normalize_search_text(value):
    if value is None:
        return ''
    s = normalize_digits(str(value))
    s = s.translate(_ARABIC_TO_PERSIAN)
    s = re.sub(r'\s+', ' ', s).strip()
    return s.casefold()


def escape_like(value):
    # Escape LIKE wildcards; used with ESCAPE '\\'
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
