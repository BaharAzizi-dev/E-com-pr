"""Persian/RTL helpers: Jalali dates, toman/rial formatting, digit conversion."""
import jdatetime
from persiantools import digits


def to_jalali(dt):
    """Convert a (naive/aware) datetime to a Jalali date string."""
    if dt is None:
        return ''
    jdt = jdatetime.datetime.fromgregorian(datetime=dt)
    return jdt.strftime('%Y/%m/%d')


def format_rials(amount, grouping=True):
    """Format an integer rial amount with digit grouping, Persian digits."""
    if amount is None:
        return ''
    s = f'{int(amount):,}' if grouping else str(int(amount))
    # convert Latin digits to Persian
    return digits.en_to_fa(s)


def rials_to_toman(amount):
    """Convert rials to toman (divide by 10)."""
    if amount is None:
        return 0
    return int(amount) // 10


def format_toman(amount, grouping=True):
    return format_rials(rials_to_toman(amount), grouping=grouping)


def relative_time(dt, now=None):
    """Persian relative time such as '۲ دقیقه پیش' with Persian digits."""
    from django.utils import timezone

    if dt is None:
        return ''
    if now is None:
        now = timezone.now()
    seconds = max(0, int((now - dt).total_seconds()))
    if seconds < 60:
        return 'لحظاتی پیش'
    minutes = seconds // 60
    if minutes < 60:
        return f'{format_rials(minutes, grouping=False)} دقیقه پیش'
    hours = minutes // 60
    if hours < 24:
        return f'{format_rials(hours, grouping=False)} ساعت پیش'
    days = hours // 24
    return f'{format_rials(days, grouping=False)} روز پیش'


def normalize_digits(value):
    """Convert Persian/Arabic digits in input to Latin digits."""
    if value is None:
        return value
    return digits.fa_to_en(str(value))


_ARABIC_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')


def parse_whole_number(value):
    """Parse a non-negative whole number typed by a person.

    Accepts Persian, Arabic-Indic or Latin digits with surrounding whitespace.
    Rejects empty input, signs, decimal points and any text/unit (such as
    ``"5 بسته"``), raising ``ValueError`` so callers can attach their own
    field-specific Persian message.
    """
    if value is None:
        raise ValueError('empty')
    text = normalize_digits(str(value)).strip().translate(_ARABIC_DIGITS)
    if not text or not text.isascii() or not text.isdigit():
        raise ValueError('not a non-negative whole number')
    return int(text)


def parse_jalali_date(value):
    """Parse a Jalali ``YYYY/MM/DD`` (or ``YYYY-MM-DD``) input to a date.

    Returns ``None`` for blank input and raises ``ValueError`` for malformed or
    impossible dates. Persian/Arabic digits are accepted.
    """
    if value is None:
        return None
    text = normalize_digits(str(value)).strip()
    if not text:
        return None
    parts = text.replace('-', '/').split('/')
    if len(parts) != 3:
        raise ValueError('date must be YYYY/MM/DD')
    try:
        year, month, day = (int(part) for part in parts)
        return jdatetime.date(year, month, day).togregorian()
    except (TypeError, ValueError) as exc:
        raise ValueError('invalid Jalali date') from exc
