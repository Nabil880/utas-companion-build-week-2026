from django.core.management.base import BaseCommand, CommandError

from apps.final_year_projects import title_bank_services
from apps.final_year_projects.models import FYPProposal


class Command(BaseCommand):
    help = (
        "Report previous completed FYP projects bank coverage and optional proposal "
        "similarity diagnostics."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--branch",
            default="",
            help="Optional branch filter for bank record counts.",
        )
        parser.add_argument(
            "--unit",
            default="",
            help="Optional unit filter (icontains) for bank record counts.",
        )
        parser.add_argument(
            "--specialization",
            default="",
            help="Optional specialization filter (icontains) for bank record counts.",
        )
        parser.add_argument(
            "--proposal-id",
            type=int,
            default=None,
            help="Optional proposal id for candidate/match diagnostics.",
        )
        parser.add_argument(
            "--lookback",
            type=int,
            default=title_bank_services.DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
            help="FYP semester lookback window for similarity diagnostics.",
        )
        parser.add_argument(
            "--include-staff-names",
            action="store_true",
            help="Include supervisor names in match output (admin diagnostics only).",
        )

    def handle(self, *args, **options):
        proposal = None
        proposal_id = options.get("proposal_id")
        if proposal_id is not None:
            proposal = (
                FYPProposal.objects.filter(pk=proposal_id)
                .select_related("assignment__template")
                .first()
            )
            if proposal is None:
                raise CommandError(f"Proposal id {proposal_id} not found.")

        report = title_bank_services.build_previous_titles_diagnostic_report(
            proposal=proposal,
            branch=str(options.get("branch") or ""),
            unit=str(options.get("unit") or ""),
            specialization=str(options.get("specialization") or ""),
            lookback=int(
                options.get("lookback")
                or title_bank_services.DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK
            ),
            include_staff_names=bool(options.get("include_staff_names")),
        )
        self.stdout.write(
            title_bank_services.format_previous_titles_diagnostic_report(report)
        )
