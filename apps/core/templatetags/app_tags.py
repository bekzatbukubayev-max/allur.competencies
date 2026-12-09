from django import template
from django.utils.safestring import mark_safe

from apps.matrix.models import LEVEL_NAMES

register = template.Library()


@register.filter
def level_name(value):
    if value is None or value == "":
        return "—"
    return LEVEL_NAMES.get(int(value), value)


@register.filter
def indent(depth, step=22):
    return int(depth or 0) * int(step) + 12


@register.filter
def tree_pad(depth):
    return mark_safe("&nbsp;&nbsp;&nbsp;" * int(depth or 0))


@register.filter
def pct(value):
    if value is None:
        return "—"
    return f"{value:g}%"


@register.filter
def pct_class(value):
    if value is None:
        return ""
    if value >= 85:
        return "ok"
    if value >= 60:
        return "warn"
    return "bad"


@register.filter
def get(mapping, key):
    if mapping is None:
        return None
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def contains(container, item):
    return item in container


@register.simple_tag(takes_context=True)
def nav_active(context, *prefixes, exclude=None):
    path = context["request"].path
    if exclude and path.startswith(exclude):
        return ""
    for p in prefixes:
        if (p == "/" and path == "/") or (p != "/" and path.startswith(p)):
            return "active"
    return ""
