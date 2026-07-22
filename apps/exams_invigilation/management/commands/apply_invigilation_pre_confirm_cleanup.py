from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.services.pre_confirm_cleanup_services import (
    DEMO_CLEANUP_RAW_NAME,
    DEMO_FRAGMENT_RAW_NAME,
    run_pre_confirm_cleanup,
)

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Apply INVIG-1U pre-confirm cleanup: Teams-verified DemoCleanup resolution and "
        "fragment assignment suppression. Dry-run by default."
    )

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key.")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Explicit dry-run (default when --apply is not passed).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply DemoCleanup resolution and DemoFragment fragment suppression.",
        )
        parser.add_argument(
            "--actor-username",
            default="",
            help="Username for audit attribution (defaults to first active superuser on --apply).",
        )

    def handle(self, *args, **options):
        cycle_id = options["cycle_id"]
        apply = options["apply"]
        dry_run = not apply or options["dry_run"]

        try:
            cycle = InvigilationCycle.objects.get(pk=cycle_id)
        except InvigilationCycle.DoesNotExist as exc:
            raise CommandError(f"Invigilation cycle {cycle_id} was not found.") from exc

        actor = None
        if options["actor_username"]:
            actor = User.objects.filter(username=options["actor_username"], is_active=True).first()
            if not actor:
                raise CommandError(f"Active user {options['actor_username']!r} was not found.")
        elif apply:
            actor = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
            if not actor:
                raise CommandError("No active superuser available for audit attribution on --apply.")

        report = run_pre_confirm_cleanup(cycle=cycle, actor=actor, dry_run=dry_run)

        self.stdout.write(f"Pre-confirm cleanup — {report.cycle_title} (cycle {report.cycle_id})")
        self.stdout.write(f"Mode: {'DRY-RUN' if dry_run else 'APPLY'}")
        self.stdout.write("")
        self.stdout.write("DemoCleanup resolution:")
        self.stdout.write(f"  Raw name: {DEMO_CLEANUP_RAW_NAME}")
        self.stdout.write(f"  Profile ID: {report.demo_cleanup.profile_id or '—'}")
        self.stdout.write(f"  Profile created: {report.demo_cleanup.profile_created}")
        self.stdout.write(f"  Match confirmed: {report.demo_cleanup.match_confirmed}")
        self.stdout.write(f"  Assignments updated: {report.demo_cleanup.assignments_updated}")
        self.stdout.write(f"  Alias created: {report.demo_cleanup.alias_created}")
        self.stdout.write(f"  Alias updated: {report.demo_cleanup.alias_updated}")
        if report.demo_cleanup.old_conflicted_alias_id:
            self.stdout.write(
                f"  Old conflicted alias preserved: #{report.demo_cleanup.old_conflicted_alias_id} "
                f"(profile #{report.demo_cleanup.old_conflicted_profile_id} "
                f"{report.demo_cleanup.old_conflicted_profile_name!r})"
            )
        self.stdout.write("")
        self.stdout.write("DemoFragment fragment suppression:")
        self.stdout.write(f"  Raw name: {DEMO_FRAGMENT_RAW_NAME}")
        self.stdout.write(f"  Match status: {report.demo_fragment.match_status or '—'}")
        self.stdout.write(f"  Assignments cancelled: {report.demo_fragment.assignments_cancelled}")
        if report.demo_fragment.assignment_ids:
            self.stdout.write(f"  Assignment IDs: {', '.join(str(i) for i in report.demo_fragment.assignment_ids)}")
