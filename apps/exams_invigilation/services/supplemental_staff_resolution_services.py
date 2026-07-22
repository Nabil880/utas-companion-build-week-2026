"""Resolve verified supplemental-only invigilation staff identities (INVIG-1Z-D)."""

from __future__ import annotations

from dataclasses import dataclass, field

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.utils import timezone

from apps.accounts.committee_reconciliation import _profiles_for_name
from apps.accounts.models import StaffProfile
from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT
from apps.exams_invigilation.audit import log_invigilation
from apps.exams_invigilation.models import (
    InvigilationAssignment,
    InvigilationCycle,
    InvigilationDutyLedgerEntry,
    InvigilationStaffNameAlias,
    InvigilationStaffNameMatch,
    PdfExtractionRun,
)
from apps.exams_invigilation.parser.supplemental_duty_parser import (
    _expand_supplemental_staff_names,
    parse_supplemental_duties_from_pdf,
)
from apps.exams_invigilation.services.staff_matching import invigilator_identity_key
from apps.exams_invigilation.staff_profile_reconciliation import (
    TeamsStaffEntry,
    _create_user_and_profile,
    _find_profile_by_email,
)

VERIFIED_MAPPING_NOTES = "Teams-verified supplemental mapping provided by Head (INVIG-1Z-D)."

DEMO_COMBINED_RAW = "Dr. Demo Supplemental Theta / Dr. Demo Supplemental Iota"


@dataclass
class VerifiedSupplementalMapping:
    raw_name: str
    email: str
    display_name: str = ""
    duty_codes: list[str] = field(default_factory=list)


@dataclass
class SupplementalResolutionRow:
    raw_name: str
    profile_id: int | None = None
    profile_name: str = ""
    email: str = ""
    duty_codes: list[str] = field(default_factory=list)
    source_sections: list[str] = field(default_factory=list)
    profile_created: bool = False
    match_updated: bool = False
    alias_id: int | None = None
    alias_created: bool = False
    ledger_entries_updated: int = 0


@dataclass
class SupplementalResolutionReport:
    cycle_id: int
    cycle_title: str = ""
    combined_rows_split: int = 0
    ledger_rebuilt: bool = False
    rows: list[SupplementalResolutionRow] = field(default_factory=list)


CYCLE_5_VERIFIED_MAPPINGS: tuple[VerifiedSupplementalMapping, ...] = (
    VerifiedSupplementalMapping(
        raw_name="Dr. Demo Supplemental Alpha",
        email="demo.supplemental.01@example.com",
        display_name="Dr. Demo Supplemental Alpha",
        duty_codes=["S17"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Mr. Demo Supplemental Beta",
        email="demo.supplemental.02@example.com",
        display_name="Demo Supplemental Beta",
        duty_codes=["S67"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Mrs. Demo Supplemental Gamma",
        email="demo.supplemental.03@example.com",
        display_name="Demo Supplemental Gamma",
        duty_codes=["S60", "SRD33"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Mrs. Demo Supplemental Delta",
        email="demo.supplemental.04@example.com",
        display_name="Demo Supplemental Delta",
        duty_codes=["S68", "SRD4"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Ms. Demo Supplemental Epsilon",
        email="demo.supplemental.05@example.com",
        display_name="Ms. Demo Supplemental Epsilon",
        duty_codes=["SRD32"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Demo Supplemental Zeta",
        email="demo.supplemental.06@example.com",
        display_name="Ms. Demo Supplemental Zeta",
        duty_codes=["S58"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Demo Supplemental Eta",
        email="demo.supplemental.07@example.com",
        display_name="Mr. Demo Supplemental Eta",
        duty_codes=["S57", "SRD1"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Dr. Demo Supplemental Theta",
        email="demo.supplemental.08@example.com",
        display_name="Demo Supplemental Theta",
        duty_codes=["S92"],
    ),
    VerifiedSupplementalMapping(
        raw_name="Dr. Demo Supplemental Iota",
        email="demo.supplemental.09@example.com",
        display_name="Dr. Demo Supplemental Iota",
        duty_codes=["S92"],
    ),
)


def _latest_completed_run(cycle: InvigilationCycle) -> PdfExtractionRun | None:
    return (
        cycle.extraction_runs.filter(status=PdfExtractionRun.STATUS_COMPLETED)
        .order_by("-run_number")
        .first()
    )


def _find_verified_profile(mapping: VerifiedSupplementalMapping) -> tuple[StaffProfile | None, bool]:
    profile = _find_profile_by_email(mapping.email)
    if profile:
        return profile, False
    candidates = _profiles_for_name(mapping.display_name or mapping.raw_name, mapping.email)
    if len(candidates) == 1:
        return candidates[0], False
    return None, False


def _create_verified_profile_if_needed(mapping: VerifiedSupplementalMapping) -> tuple[StaffProfile, bool]:
    profile, _ = _find_verified_profile(mapping)
    if profile:
        return profile, False
    entry = TeamsStaffEntry(
        full_name=mapping.display_name or mapping.raw_name,
        email=mapping.email,
        chat_id=mapping.email,
        job_title="Lecturer",
        department_path="Engineering Department / Mechanical",
        department=CANONICAL_ENGINEERING_DEPT,
        unit="Mechanical & Chemical Engineering",
        branch="Muscat",
        work_phone="6203",
        source_block=0,
    )
    _, profile = _create_user_and_profile(entry)
    return profile, True


@transaction.atomic
def resplit_combined_supplemental_ledger_entries(
    cycle: InvigilationCycle,
    *,
    extraction_run: PdfExtractionRun | None = None,
) -> int:
    """Split combined slash-separated supplemental ledger rows into per-staff entries."""
    run = extraction_run or _latest_completed_run(cycle)
    if not run:
        return 0

    split_count = 0
    combined_entries = list(
        InvigilationDutyLedgerEntry.objects.filter(
            extraction_run=run,
            duty_type__in=[
                InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY,
                InvigilationDutyLedgerEntry.DUTY_TYPE_SRD,
            ],
            raw_staff_name__contains="/",
        )
    )
    for entry in combined_entries:
        names, source_raw = _expand_supplemental_staff_names(entry.raw_staff_name)
        if len(names) < 2:
            continue
        entry.delete()
        split_count += 1
        for individual_name in names:
            InvigilationDutyLedgerEntry.objects.update_or_create(
                extraction_run=run,
                normalized_identity_key=invigilator_identity_key(individual_name),
                duty_code=entry.duty_code,
                source_section=entry.source_section,
                defaults={
                    "cycle": cycle,
                    "raw_staff_name": individual_name,
                    "duty_type": entry.duty_type,
                    "source_page": entry.source_page,
                    "linked_exam_duty": entry.linked_exam_duty,
                    "staff_profile_id": None,
                    "date_label": entry.date_label,
                    "session_label": source_raw or entry.session_label,
                    "room_number": entry.room_number,
                    "course_code": entry.course_code,
                    "course_title": entry.course_title,
                    "counts_toward_official_total": entry.counts_toward_official_total,
                },
            )
    return split_count


@transaction.atomic
def rebuild_supplemental_ledger_from_pdf(cycle: InvigilationCycle) -> bool:
    """Re-parse supplemental duties from source PDF and rebuild ledger (preserves schedule/chart)."""
    run = _latest_completed_run(cycle)
    if not run or not cycle.source_pdf:
        return False
    cycle.source_pdf.open("rb")
    try:
        pdf_bytes = cycle.source_pdf.read()
    finally:
        cycle.source_pdf.close()
    supplemental = parse_supplemental_duties_from_pdf(pdf_bytes).entries
    InvigilationDutyLedgerEntry.objects.filter(
        extraction_run=run,
        duty_type__in=[
            InvigilationDutyLedgerEntry.DUTY_TYPE_STANDBY,
            InvigilationDutyLedgerEntry.DUTY_TYPE_SRD,
        ],
    ).delete()
    from apps.exams_invigilation.services.ledger_persistence_services import _create_ledger_entry

    codes_by_identity: dict[str, set[str]] = {}
    for entry in supplemental:
        _create_ledger_entry(
            cycle=cycle,
            extraction_run=run,
            raw_staff_name=entry.raw_staff_name,
            duty_code=entry.duty_code,
            duty_type=entry.duty_type,
            source_section=entry.source_section,
            source_page=entry.source_page,
            date_label=entry.date_label,
            session_label=entry.source_raw_cell or entry.session_label,
            room_number=entry.room_number,
            course_code=entry.course_code,
            course_title=entry.course_title,
            codes_by_identity=codes_by_identity,
        )
    return True


@transaction.atomic
def apply_verified_supplemental_mapping(
    *,
    cycle: InvigilationCycle,
    mapping: VerifiedSupplementalMapping,
    actor: AbstractBaseUser | None,
    dry_run: bool = True,
) -> SupplementalResolutionRow:
    from apps.exams_invigilation.services import staff_alias_services, staff_matching_review_services

    row = SupplementalResolutionRow(
        raw_name=mapping.raw_name,
        email=mapping.email,
        duty_codes=list(mapping.duty_codes),
    )
    run = _latest_completed_run(cycle)
    if run:
        entries = InvigilationDutyLedgerEntry.objects.filter(
            extraction_run=run,
            raw_staff_name=mapping.raw_name,
        )
        row.source_sections = sorted({entry.source_section for entry in entries})
        if not row.duty_codes:
            row.duty_codes = sorted({entry.duty_code for entry in entries})

    if mapping.email == "demo.supplemental.04@example.com" and not dry_run:
        profile, created = _create_verified_profile_if_needed(mapping)
    else:
        profile, created = _find_verified_profile(mapping)

    if not profile:
        return row

    row.profile_id = profile.pk
    row.profile_name = profile.name
    row.profile_created = created

    if dry_run:
        row.match_updated = True
        row.alias_created = True
        row.ledger_entries_updated = InvigilationDutyLedgerEntry.objects.filter(
            cycle=cycle,
            raw_staff_name=mapping.raw_name,
            staff_profile__isnull=True,
        ).count()
        return row

    identity_key = invigilator_identity_key(mapping.raw_name)
    match, _created = InvigilationStaffNameMatch.objects.update_or_create(
        cycle=cycle,
        normalized_name=identity_key,
        defaults={
            "raw_name": mapping.raw_name,
            "status": InvigilationStaffNameMatch.STATUS_CONFIRMED,
            "staff_profile": profile,
            "confirmed_by": actor,
            "confirmed_at": timezone.now(),
            "remarks": VERIFIED_MAPPING_NOTES,
            "auto_match_status": InvigilationAssignment.MATCH_CONFIRMED,
        },
    )
    row.match_updated = True

    before_alias = InvigilationStaffNameAlias.objects.filter(
        normalized_name=identity_key,
        unit=cycle.unit or "",
        branch=cycle.branch or "",
        status=InvigilationStaffNameAlias.STATUS_ACTIVE,
    ).first()
    alias = staff_alias_services.create_or_update_alias(
        user=actor,
        cycle=cycle,
        raw_name=mapping.raw_name,
        staff_profile=profile,
        source=InvigilationStaffNameAlias.SOURCE_IMPORTED,
        notes=VERIFIED_MAPPING_NOTES,
    )
    row.alias_id = alias.pk
    row.alias_created = not before_alias

    staff_matching_review_services._apply_profile_to_cycle_names(
        cycle,
        normalized_name=identity_key,
        profile=profile,
        match_status=InvigilationAssignment.MATCH_CONFIRMED,
    )
    row.ledger_entries_updated = InvigilationDutyLedgerEntry.objects.filter(
        cycle=cycle,
        normalized_identity_key=identity_key,
        staff_profile=profile,
    ).count()

    if actor:
        log_invigilation(
            actor,
            "INVIGILATION_SUPPLEMENTAL_STAFF_PROFILE_RESOLVED",
            "InvigilationCycle",
            cycle.pk,
            after={
                "raw_staff_name": mapping.raw_name,
                "staff_profile_id": profile.pk,
                "staff_profile_name": profile.name,
                "staff_profile_email": profile.email,
                "duty_codes": row.duty_codes,
                "source_sections": row.source_sections,
                "created_profile": row.profile_created,
                "correction_id": alias.pk,
                "correction_created": row.alias_created,
            },
        )
    return row


@transaction.atomic
def resolve_cycle_supplemental_staff(
    cycle: InvigilationCycle,
    *,
    actor: AbstractBaseUser | None = None,
    mappings: tuple[VerifiedSupplementalMapping, ...] | None = None,
    dry_run: bool = True,
    rebuild_ledger_from_pdf: bool = True,
) -> SupplementalResolutionReport:
    from apps.exams_invigilation.services import staff_matching_review_services
    from apps.exams_invigilation.services.ledger_profile_backfill_services import (
        backfill_ledger_staff_profiles_for_cycle,
    )

    report = SupplementalResolutionReport(
        cycle_id=cycle.pk,
        cycle_title=cycle.title,
    )
    if rebuild_ledger_from_pdf and not dry_run:
        report.ledger_rebuilt = rebuild_supplemental_ledger_from_pdf(cycle)
    elif not dry_run:
        report.combined_rows_split = resplit_combined_supplemental_ledger_entries(cycle)

    verified = mappings or CYCLE_5_VERIFIED_MAPPINGS
    for mapping in verified:
        report.rows.append(
            apply_verified_supplemental_mapping(
                cycle=cycle,
                mapping=mapping,
                actor=actor,
                dry_run=dry_run,
            )
        )

    if not dry_run:
        combined_key = invigilator_identity_key(DEMO_COMBINED_RAW)
        InvigilationStaffNameMatch.objects.filter(
            cycle=cycle,
            normalized_name=combined_key,
        ).delete()
        backfill_ledger_staff_profiles_for_cycle(cycle)
        staff_matching_review_services.sync_staff_name_matches_for_cycle(cycle)

    return report
