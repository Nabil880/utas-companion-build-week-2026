from django.core.management.base import BaseCommand

from apps.accounts.committee_linking import (
    apply_committee_link_report,
    build_committee_link_report,
    format_committee_link_report,
)


class Command(BaseCommand):
    help = (
        "Link existing Committee rows to canonical CommitteeDefinition records. "
        "Dry-run by default; pass --apply to persist links."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Persist definition links (default is dry-run only).",
        )

    def handle(self, *args, **options):
        report = build_committee_link_report()
        if options["apply"]:
            updated = apply_committee_link_report(report)
            self.stdout.write(
                self.style.SUCCESS(f"Applied {updated} committee definition link(s).")
            )
        self.stdout.write(format_committee_link_report(report, apply_mode=options["apply"]))
