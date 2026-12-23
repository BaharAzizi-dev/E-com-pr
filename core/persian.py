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
