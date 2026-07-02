from django import template

from apps.ejada.display_labels import internal_code_label, kr_heading, objective_heading

register = template.Library()


register.filter("ejada_objective_heading", objective_heading)
register.filter("ejada_kr_heading", kr_heading)
register.filter("ejada_internal_code", internal_code_label)
