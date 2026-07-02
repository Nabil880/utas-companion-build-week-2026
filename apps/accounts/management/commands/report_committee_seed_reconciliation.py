from django.core.management.base import BaseCommand

from apps.accounts.committee_reconciliation import (
    build_reconciliation_report,
    format_reconciliation_report,
)
from apps.accounts.committee_seed import eece_muscat_s2_2526


class Command(BaseCommand):
    help = "Dry-run reconciliation of EECE Muscat committee seed names against StaffProfile rows."

    def handle(self, *args, **options):
        report = build_reconciliation_report(eece_muscat_s2_2526)
        self.stdout.write(format_reconciliation_report(report))
