"""
Report and optionally backfill CDPDocument.branch from owner StaffProfile.branch.

Does not use catalog Course.branch. Legacy rows that cannot be safely backfilled are listed for admin correction.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.accounts.models import StaffProfile
from apps.cdp_builder.models import CDPDocument


class Command(BaseCommand):
    help = (
        "Report CDPs with missing branch; optionally backfill from owner StaffProfile.branch only."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write branch from owner StaffProfile when reliable (default: report only).",
        )

    def handle(self, *args, **options):
        apply = bool(options.get("apply"))
        missing_qs = CDPDocument.objects.filter(Q(branch="") | Q(branch__isnull=True)).select_related(
            "owner"
        )
        total_missing = missing_qs.count()
        self.stdout.write(f"CDPs with missing branch: {total_missing}")

        backfilled = 0
        unresolved: list[str] = []

        for doc in missing_qs.order_by("id"):
            profile = StaffProfile.objects.filter(user_id=doc.owner_id).first()
            owner_label = getattr(doc.owner, "username", doc.owner_id)
            if not profile:
                unresolved.append(
                    f"id={doc.pk} course={doc.course_code} owner={owner_label} reason=no_staff_profile"
                )
                continue
            branch = (profile.branch or "").strip()
            if not branch:
                unresolved.append(
                    f"id={doc.pk} course={doc.course_code} owner={owner_label} reason=owner_branch_blank"
                )
                continue
            if apply:
                doc.branch = branch
                doc.save(update_fields=["branch", "updated_at"])
            backfilled += 1
            self.stdout.write(
                self.style.SUCCESS(
                    f"{'Backfilled' if apply else 'Would backfill'} id={doc.pk} "
                    f"course={doc.course_code} branch={branch}"
                )
            )

        self.stdout.write("")
        self.stdout.write(f"Backfill candidates (reliable owner profile): {backfilled}")
        self.stdout.write(f"Unresolved (manual admin correction): {len(unresolved)}")
        for line in unresolved:
            self.stdout.write(self.style.WARNING(line))

        if not apply and backfilled:
            self.stdout.write("")
            self.stdout.write("Re-run with --apply to persist backfills.")
