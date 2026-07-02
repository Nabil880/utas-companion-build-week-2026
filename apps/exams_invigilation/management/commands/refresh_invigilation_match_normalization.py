from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import InvigilationCycle
from apps.exams_invigilation.services.staff_name_variants import refresh_pending_normalized_names

User = get_user_model()


class Command(BaseCommand):
    help = "Refresh pending invigilation staff match normalized names and merge equivalent variants."

    def add_arguments(self, parser):
        parser.add_argument("cycle_id", type=int, help="Invigilation cycle primary key.")

    def handle(self, *args, **options):
        cycle_id = options["cycle_id"]
        try:
            cycle = InvigilationCycle.objects.get(pk=cycle_id)
        except InvigilationCycle.DoesNotExist as exc:
            raise CommandError(f"Invigilation cycle {cycle_id} was not found.") from exc

        report = refresh_pending_normalized_names(cycle)
        self.stdout.write(
            f"Pending scanned: {report['pending_scanned']}; "
            f"normalized updated: {report['normalized_updated']}; "
            f"duplicates merged: {report['duplicates_merged']}"
        )
        for line in report.get("changes", []):
            self.stdout.write(f"  - {line}")
