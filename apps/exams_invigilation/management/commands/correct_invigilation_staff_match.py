from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.services import staff_matching_review_services

User = get_user_model()


class Command(BaseCommand):
    help = "Correct one wrong confirmed invigilation staff name match for a cycle."

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key.")
        parser.add_argument("raw_name", type=str, help="Exact raw PDF staff name to correct.")
        parser.add_argument(
            "--remarks",
            default="",
            help="Optional correction note stored on the match row and disabled alias.",
        )
        parser.add_argument(
            "--actor-username",
            default="",
            help="Username for audit attribution (defaults to first active superuser).",
        )

    def handle(self, *args, **options):
        cycle_id = options["cycle_id"]
        raw_name = options["raw_name"].strip()
        if not raw_name:
            raise CommandError("raw_name is required.")

        try:
            cycle = InvigilationCycle.objects.get(pk=cycle_id)
        except InvigilationCycle.DoesNotExist as exc:
            raise CommandError(f"Invigilation cycle {cycle_id} was not found.") from exc

        actor = None
        if options["actor_username"]:
            actor = User.objects.filter(username=options["actor_username"], is_active=True).first()
            if not actor:
                raise CommandError(f"Active user {options['actor_username']!r} was not found.")
        else:
            actor = User.objects.filter(is_superuser=True, is_active=True).order_by("pk").first()
        if not actor:
            raise CommandError("No active superuser available for audit attribution.")

        result = staff_matching_review_services.correct_incorrect_staff_match(
            user=actor,
            cycle=cycle,
            raw_name=raw_name,
            remarks=options["remarks"],
        )
        if not result.success:
            raise CommandError(result.message)

        self.stdout.write(
            self.style.SUCCESS(
                f"Corrected {result.raw_name!r}: "
                f"reverted profile {result.old_profile_name} ({result.old_profile_id}) "
                f"to {result.new_status}; "
                f"aliases disabled={result.aliases_disabled}, "
                f"assignments={result.assignment_updates}, "
                f"chart rows={result.chart_updates}."
            )
        )
