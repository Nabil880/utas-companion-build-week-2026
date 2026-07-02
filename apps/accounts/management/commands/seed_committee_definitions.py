from django.core.management.base import BaseCommand

from apps.accounts.committee_definitions import seed_definitions_from_module
from apps.accounts.committee_seed import eece_muscat_s2_2526


class Command(BaseCommand):
    help = "Seed canonical CommitteeDefinition rows (definitions only, no memberships)."

    def handle(self, *args, **options):
        counts = seed_definitions_from_module(eece_muscat_s2_2526)
        self.stdout.write(
            self.style.SUCCESS(
                f"Committee definitions seeded: created={counts['created']} updated={counts['updated']}"
            )
        )
