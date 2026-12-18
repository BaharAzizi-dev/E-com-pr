"""Template filters that expose core.persian helpers to templates (NFR-01)."""
from django import template

from core.persian import format_rials, format_toman, to_jalali

register = template.Library()


@register.filter
def jalali(value):
    """Render a datetime as a Jalali (Solar Hijri) date string."""
    if value in (None, ''):
        return ''
    return to_jalali(value)


@register.filter
def toman(value):
    """Render an integer rial amount as grouped toman with Persian digits."""
    if value in (None, ''):
        return ''
    return format_toman(value)


@register.filter
def rials(value):
    """Render an integer rial amount with grouping and Persian digits."""
    if value in (None, ''):
        return ''
    return format_rials(value)


@register.filter
def get_item(mapping, key):
    """Read one key from a dict in a template (blank when absent)."""
    if not hasattr(mapping, 'get'):
        return ''
    return mapping.get(key, '')
