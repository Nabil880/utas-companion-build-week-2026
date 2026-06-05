from django import template

register = template.Library()


@register.filter
def pct(value):
    """Convert weightage (0–1) to percentage (0–100) for display."""
    if value is None:
        return ""
    try:
        return f"{float(value) * 100:.1f}"
    except (TypeError, ValueError):
        return ""


@register.filter
def clolabel(clo):
    """Return CLO label for a CLO object, e.g. CLO1."""
    if clo is None:
        return ""
    return f"CLO{clo.clo_no}"
