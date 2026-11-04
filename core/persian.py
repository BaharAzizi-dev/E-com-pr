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


def normalize_digits(value):
    """Convert Persian/Arabic digits in input to Latin digits."""
    if value is None:
        return value
    return digits.fa_to_en(str(value))
