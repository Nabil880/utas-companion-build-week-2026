"""
Read-only audit of duplicate student_id rows across advisors. Optional --archive-incomplete is a
no-op until AdvisingStudentProfile gains an explicit inactive/archived field (data is never deleted).
"""

from __future__ import annotations

import sys

from django.core.management.base import BaseCommand

from apps.advising.advising_profile_resolution import (
    list_student_ids_with_multiple_profiles,
    profile_is_valid_for_projection,
    resolve_active_advising_profile,
)
from apps.advising.models import AdvisingStudentProfile


class Command(BaseCommand):
    help = "List duplicate student_id profile groups and resolution outcome (read-only; no deletes)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Default behavior: print audit only (same as running without --archive-incomplete).",
        )
        parser.add_argument(
            "--archive-incomplete",
            action="store_true",
            help="Not supported: AdvisingStudentProfile has no archive/inactive flag; no rows are modified.",
        )

    def handle(self, *args, **options):
        archive = options.get("archive_incomplete")
        if archive:
            self.stdout.write(
                "This model has no is_archived / inactive field; --archive-incomplete does not modify data.\n"
                "Use advising_projection_preflight duplicate warnings as cleanup candidates.\n"
            )

        dup_sids = list_student_ids_with_multiple_profiles()
        self.stdout.write(f"Student IDs with >1 profile row: {len(dup_sids)}\n")
        for sid in dup_sids:
            res = resolve_active_advising_profile(student_id=sid)
            rows = AdvisingStudentProfile.objects.filter(student_id=sid).select_related("latest_transcript_artifact")
            self.stdout.write(f"\n[{sid}] resolution_status={res.status}")
            for p in rows.order_by("pk"):
                ok, reason = profile_is_valid_for_projection(p)
                self.stdout.write(
                    f"  pk={p.pk} advisor_id={p.advisor_id} spec={p.specialization!r} "
                    f"valid={ok} ({reason or 'ok'}) transcript={bool(p.latest_transcript_artifact_id)}"
                )
            if res.resolved:
                self.stdout.write(f"  => canonical pk={res.resolved.pk}")
            else:
                self.stdout.write(f"  => {res.ambiguity_detail}")
        sys.exit(0)
