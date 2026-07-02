from django.core.management.base import BaseCommand

from apps.final_year_projects import title_bank_services
from apps.final_year_projects.models import FYPTemplate, FYPUnitCycle


class Command(BaseCommand):
    help = (
        "Backfill the previous completed FYP projects bank from workspace-ready "
        "HoU-approved proposals with assigned students."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--cycle-id",
            type=int,
            default=None,
            help="Limit sync to proposals under this FYP unit cycle id.",
        )
        parser.add_argument(
            "--template-id",
            type=int,
            default=None,
            help="Limit sync to proposals under this FYP template id.",
        )
        parser.add_argument(
            "--all-history",
            action="store_true",
            help="Sync all eligible completed projects regardless of lookback window.",
        )
        parser.add_argument(
            "--lookback",
            type=int,
            default=title_bank_services.DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK,
            help="Include eligible completed projects from the last N FYP semesters (Spring/Fall).",
        )

    def handle(self, *args, **options):
        cycle = None
        template = None
        cycle_id = options.get("cycle_id")
        template_id = options.get("template_id")
        if cycle_id is not None:
            cycle = FYPUnitCycle.objects.filter(pk=cycle_id).first()
            if cycle is None:
                self.stderr.write(self.style.ERROR(f"Cycle id {cycle_id} not found."))
                return
        if template_id is not None:
            template = FYPTemplate.objects.filter(pk=template_id).first()
            if template is None:
                self.stderr.write(self.style.ERROR(f"Template id {template_id} not found."))
                return
        counts = title_bank_services.sync_previous_titles_from_approved_proposals(
            cycle=cycle,
            template=template,
            all_history=bool(options.get("all_history")),
            lookback=int(options.get("lookback") or title_bank_services.DEFAULT_FYP_PREVIOUS_PROJECTS_LOOKBACK),
        )
        self.stdout.write(
            self.style.SUCCESS(
                "Previous completed FYP projects bank sync complete: "
                f"created={counts['created']}, updated={counts['updated']}, "
                f"skipped={counts['skipped']}, excluded_no_students={counts['excluded_no_students']}, "
                f"excluded_not_hou_approved={counts['excluded_not_hou_approved']}, "
                f"excluded_summer={counts['excluded_summer']}, "
                f"excluded_outside_lookback={counts['excluded_outside_lookback']}, "
                f"deactivated={counts['deactivated']}"
            )
        )
