from django import template

register = template.Library()


@register.filter
def get_form_field(form, field_name):
    if field_name not in form.fields:
        return None
    return form[field_name]
