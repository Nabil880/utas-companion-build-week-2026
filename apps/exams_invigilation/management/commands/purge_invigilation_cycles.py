from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import InvigilationCycle, InvigilationStaffNameAlias
from apps.exams_invigilation.services.cycle_delete_services import delete_invigilation_cycle

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Remove invigilation cycles and cycle-scoped duty data while preserving "
        "saved staff-name corrections and staff profiles. Dry-run by default."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Explicit dry-run (default when --apply is not passed).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Delete matching invigilation cycles.",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Required with --apply to confirm bulk deletion.",
        )
        parser.add_argument(
            "--unit",
            default="",
            help="Optional unit filter (exact match).",
        )
        parser.add_argument(
            "--branch",
            default="",
            help="Optional branch filter (exact match).",
        )
        parser.add_argument(
            "--reason",
            default="purge_invigilation_cycles command",
            help="Reason recorded in audit entries.",
        )
        parser.add_argument(
            "--actor-username",
            default="",
            help="Username for audit attribution (defaults to first active superuser on --apply).",
        )

    def handle(self, *args, **options):
        apply = options["apply"]
        dry_run = not apply or options["dry_run"]
        if apply and not options["confirm"]:
            raise CommandError("--apply requires --confirm for bulk cycle deletion.")

        qs = InvigilationCycle.objects.order_by("pk")
        unit = (options["unit"] or "").strip()
        branch = (options["branch"] or "").strip()
        if unit:
            qs = qs.filter(unit=unit)
        if branch:
            qs = qs.filter(branch=branch)
        cycles = list(qs)

        actor = None
        if options["actor_username"]:
            actor = User.objects.filter(username=options["actor_username"], is_active=True).first()
            if not actor:
                raise CommandError(f"Active user {options['actor_username']!r} was not found.")
        elif apply:
            actor = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
            if not actor:
                raise CommandError("No active superuser available for audit attribution on --apply.")

        corrections_before = InvigilationStaffNameAlias.objects.count()
        self.stdout.write(f"Mode: {'DRY-RUN' if dry_run else 'APPLY'}")
        self.stdout.write(f"Matching cycles: {len(cycles)}")
        if unit:
            self.stdout.write(f"Unit filter: {unit}")
        if branch:
            self.stdout.write(f"Branch filter: {branch}")
        self.stdout.write(f"Saved staff-name corrections before: {corrections_before}")
        self.stdout.write("")

        deleted = 0
        for cycle in cycles:
            self.stdout.write(
                f"- [{cycle.pk}] {cycle.display_title} · {cycle.get_status_display()} · "
                f"{cycle.unit} · {cycle.branch}"
            )
            if dry_run:
                continue
            delete_invigilation_cycle(
                user=actor,
                cycle=cycle,
                reason=options["reason"],
            )
            deleted += 1

        corrections_after = InvigilationStaffNameAlias.objects.count()
        self.stdout.write("")
        if dry_run:
            self.stdout.write("Dry-run only — no database changes. Pass --apply --confirm to delete cycles.")
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Deleted {deleted} cycle(s). "
                    f"Saved staff-name corrections preserved: {corrections_after} "
                    f"(was {corrections_before})."
                )
            )
