"""Report staff profiles missing branch for Ejada branch-scoped cycles."""

from django.core.management.base import BaseCommand

from apps.accounts.models import StaffProfile


class Command(BaseCommand):
    help = "List active staff profiles with blank branch (not eligible for Ejada cycle issuance)."

    def handle(self, *args, **options):
        qs = (
            StaffProfile.objects.filter(user__is_active=True)
            .select_related("user", "role")
            .order_by("unit", "name")
        )
        blank = [profile for profile in qs if not (profile.branch or "").strip()]
        if not blank:
            self.stdout.write(self.style.SUCCESS("No active staff profiles with blank branch."))
            return
        self.stdout.write(
            f"Found {len(blank)} active staff profile(s) with blank branch "
            "(skipped during Ejada objective issuance):"
        )
        for profile in blank:
            username = profile.user.username if profile.user_id else "—"
            designation = profile.designation or "—"
            unit = profile.unit or "—"
            self.stdout.write(
                f"  - {profile.name} ({username}) · unit={unit} · designation={designation}"
            )
