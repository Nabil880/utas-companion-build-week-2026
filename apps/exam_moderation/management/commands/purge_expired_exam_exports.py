"""Automatic purge of secure exam uploads after final export window expiry (EM-SEC-4E)."""

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.exam_moderation.final_export import purge_expired_final_exports
from apps.exam_moderation.views import _audit


class Command(BaseCommand):
    help = (
        "Purge secure exam uploads for approved moderation requests whose "
        "24-hour final export window has expired. Safe to run on a schedule (idempotent)."
    )

    def handle(self, *args, **options):
        result = purge_expired_final_exports(now=timezone.now(), audit_fn=_audit)
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {result['processed']} request(s); "
                f"purged {result['purged']} expired export(s)."
            )
        )
