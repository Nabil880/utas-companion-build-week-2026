from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.reconciliation_alias_seeding import (
    format_alias_seed_table,
    run_alias_seed_command,
)
from apps.exams_invigilation.staff_profile_reconciliation import default_input_path


class Command(BaseCommand):
    help = (
        "Propose or apply reconciliation-backed invigilation staff aliases for unresolved "
        "cycle name matches. Dry-run by default."
    )

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key.")
        parser.add_argument(
            "input_file",
            nargs="?",
            default="",
            help="Teams reconciliation text file (default: staff_profile_reconciliation_input.txt).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Explicit dry-run (default when --apply is not passed).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply approved alias seeds listed in --approved-raw-names.",
        )
        parser.add_argument(
            "--approved-raw-names",
            default="",
            help="Text file with exact raw PDF names approved for batch apply (one per line).",
        )
        parser.add_argument(
            "--only-high-confidence",
            action="store_true",
            help="Legacy flag; when used without --approved-raw-names, only HIGH rows are applied.",
        )

    def handle(self, *args, **options):
        cycle_id = options["cycle_id"]
        try:
            cycle = InvigilationCycle.objects.get(pk=cycle_id)
        except InvigilationCycle.DoesNotExist as exc:
            raise CommandError(f"Invigilation cycle {cycle_id} was not found.") from exc

        input_path = default_input_path(options["input_file"] or None)
        if not input_path.exists():
            raise CommandError(f"Reconciliation input file not found: {input_path}")

        approved_path = None
        if options["approved_raw_names"]:
            approved_path = default_input_path(options["approved_raw_names"])
            if not approved_path.exists():
                raise CommandError(f"Approved raw-names file not found: {approved_path}")

        apply = bool(options["apply"])
        if apply and not approved_path:
            raise CommandError("Apply mode requires --approved-raw-names.")
        if apply and options["only_high_confidence"]:
            self.stdout.write(
                self.style.WARNING(
                    "--only-high-confidence is ignored when --approved-raw-names is supplied."
                )
            )

        if apply:
            self.stdout.write(
                self.style.WARNING(
                    f"Applying approved reconciliation alias seeds to cycle {cycle_id} ({cycle.title})."
                )
            )
        else:
            self.stdout.write(
                f"Dry-run only for cycle {cycle_id} ({cycle.title}) — no database changes."
            )

        report = run_alias_seed_command(
            cycle=cycle,
            input_path=input_path,
            apply=apply,
            only_high_confidence=bool(options["only_high_confidence"]) and not approved_path,
            approved_raw_names_path=approved_path,
        )
        self.stdout.write(format_alias_seed_table(report))

        if apply:
            self.stdout.write("")
            self.stdout.write(
                self.style.SUCCESS(
                    f"Applied {report.applied_count} approved alias seed(s); "
                    f"skipped {report.skipped_apply_count}."
                )
            )
            if report.unit_scope_issues:
                self.stdout.write(
                    self.style.WARNING(
                        "Some profiles still have unit-scope issues — review before relying on scope matching."
                    )
                )
