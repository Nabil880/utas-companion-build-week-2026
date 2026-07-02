from django.db.models.signals import post_save
from django.dispatch import receiver

from . import cycle_services
from .models import FYPTemplate


@receiver(post_save, sender=FYPTemplate)
def link_fyp_template_to_unit_cycle(sender, instance: FYPTemplate, **kwargs):
    if instance.unit_cycle_id:
        return
    cycle_services.ensure_template_unit_cycle_link(instance)
