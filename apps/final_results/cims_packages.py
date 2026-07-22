"""
Handler-scoped CIMS verification package services (R7C2A).
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from apps.final_results.cims_comparison import compare_cims_package_to_cga
from apps.final_results.cims_handler_sections import (
    assigned_sections_for_handler,
    get_cims_handler_section_map,
)
from apps.final_results.models import (
    FinalResultsCimsVerification,
    FinalResultsCimsVerificationPackage,
    FinalResultsOffering,
)
from apps.final_results.section_access import user_display_name
from apps.final_results.services import offering_delivery_branch


def _handler_sort_key(package: FinalResultsCimsVerificationPackage) -> tuple:
    sections = package.assigned_sections_json or []
    first_section = sections[0] if sections else ""
    if first_section.isdigit():
        section_key: tuple[int, str | int] = (0, int(first_section))
    else:
        section_key = (1, first_section)
    return (section_key, user_display_name(package.handler).lower(), package.handler_id)


def _json_safe(value):
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def _parsed_pdf_from_upload(upload: FinalResultsCimsVerification) -> dict:
    summary = upload.extracted_summary_json if isinstance(upload.extracted_summary_json, dict) else {}
    return {
        "metadata": summary,
        "rows": upload.extracted_rows_json if isinstance(upload.extracted_rows_json, list) else [],
        "warnings": summary.get("warnings") or [],
        "parse_method": summary.get("parse_method") or "table",
    }


def get_or_create_cims_package(
    offering: FinalResultsOffering,
    handler,
    *,
    actor=None,
) -> tuple[FinalResultsCimsVerificationPackage, bool]:
    """
    Return the handler package for an offering, creating it when missing.

    ``assigned_sections_json`` is snapshotted at creation and not overwritten on reuse.
    Approval is not enforced here; upload views enforce post-approval access in R7C2B.
    """
    assigned_sections = assigned_sections_for_handler(offering, handler)
    handler_id = getattr(handler, "id", handler)

    with transaction.atomic():
        package, created = FinalResultsCimsVerificationPackage.objects.get_or_create(
            offering=offering,
            handler_id=handler_id,
            defaults={
                "assigned_sections_json": assigned_sections,
                "status": FinalResultsCimsVerificationPackage.STATUS_NOT_UPLOADED,
            },
        )

    if created and actor is not None:
        from apps.final_results.services import audit_final_results_offering

        audit_final_results_offering(
            actor,
            "FINAL_RESULTS_CIMS_PACKAGE_CREATED",
            offering,
            after={
                "package_id": package.pk,
                "handler_id": handler_id,
                "assigned_sections": assigned_sections,
                "status": package.status,
            },
        )

    return package, created


def ensure_cims_packages_for_offering(offering: FinalResultsOffering) -> list[FinalResultsCimsVerificationPackage]:
    """
    Ensure one package exists per responsible handler on the offering.

    Does not delete packages or silently refresh assigned_sections_json.
    """
    handler_map = get_cims_handler_section_map(offering)
    packages: list[FinalResultsCimsVerificationPackage] = []
    for handler in handler_map:
        package, _created = get_or_create_cims_package(offering, handler)
        packages.append(package)
    packages.sort(key=_handler_sort_key)
    return packages


def refresh_cims_package_comparison(
    package: FinalResultsCimsVerificationPackage,
) -> FinalResultsCimsVerificationPackage:
    """
    Recompute package comparison from PARSED uploads and persist summary rows/status.

    Submitted or needs-correction packages are frozen evidence snapshots.
    """
    if package.status in {
        FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD,
        FinalResultsCimsVerificationPackage.STATUS_NEEDS_CORRECTION,
    }:
        return package

    parsed_uploads = list(
        package.uploads.filter(
            parse_status=FinalResultsCimsVerification.PARSE_PARSED
        ).order_by("uploaded_at", "id")
    )
    parsed_pdfs = [_parsed_pdf_from_upload(upload) for upload in parsed_uploads]

    if parsed_pdfs:
        result = compare_cims_package_to_cga(
            package.offering,
            parsed_pdfs,
            assigned_sections=package.assigned_sections_json,
            handler=package.handler,
        )
        summary = result["comparison_summary_json"]
        rows = result["comparison_rows_json"]
        new_status = summary.get("package_status") or FinalResultsCimsVerificationPackage.STATUS_NOT_UPLOADED
    else:
        summary = {
            "assigned_sections": list(package.assigned_sections_json or []),
            "uploaded_sections": [],
            "missing_sections": list(package.assigned_sections_json or []),
            "package_status": FinalResultsCimsVerificationPackage.STATUS_NOT_UPLOADED,
            "can_submit_to_ac_head": False,
        }
        rows = []
        new_status = FinalResultsCimsVerificationPackage.STATUS_NOT_UPLOADED

    if package.status not in {
        FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD,
        FinalResultsCimsVerificationPackage.STATUS_NEEDS_CORRECTION,
    }:
        package.status = new_status

    package.comparison_summary_json = summary
    package.comparison_rows_json = rows
    package.compared_at = timezone.now()
    package.save(
        update_fields=[
            "status",
            "comparison_summary_json",
            "comparison_rows_json",
            "compared_at",
            "updated_at",
        ]
    )
    return package


def package_uploaded_sections(package: FinalResultsCimsVerificationPackage) -> list[str]:
    """Normalized section labels covered by PARSED uploads on the package."""
    sections: set[str] = set()
    for upload in package.uploads.filter(parse_status=FinalResultsCimsVerification.PARSE_PARSED):
        if upload.parsed_section:
            sections.add(upload.parsed_section)
        summary = upload.extracted_summary_json if isinstance(upload.extracted_summary_json, dict) else {}
        metadata_section = summary.get("section")
        if metadata_section:
            sections.add(str(metadata_section))
    summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
    for section in summary.get("uploaded_sections") or []:
        if section:
            sections.add(str(section))
    return sorted(sections, key=lambda value: (0, int(value)) if str(value).isdigit() else (1, str(value)))


def package_missing_sections(package: FinalResultsCimsVerificationPackage) -> list[str]:
    """Section labels still missing from the package comparison summary."""
    summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
    missing = summary.get("missing_sections")
    if isinstance(missing, list):
        return [str(section) for section in missing if section]
    assigned = set(str(section) for section in (package.assigned_sections_json or []) if section)
    uploaded = set(package_uploaded_sections(package))
    return sorted(assigned - uploaded, key=lambda value: (0, int(value)) if value.isdigit() else (1, value))


def _audit_package_payload(
    package: FinalResultsCimsVerificationPackage,
    *,
    upload: FinalResultsCimsVerification | None = None,
) -> dict:
    summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
    return {
        "offering_id": package.offering_id,
        "package_id": package.pk,
        "upload_id": upload.pk if upload else None,
        "handler_id": package.handler_id,
        "assigned_sections": list(package.assigned_sections_json or []),
        "parsed_section": upload.parsed_section if upload else None,
        "branch": offering_delivery_branch(package.offering),
        "uploaded_pdf_count": package.uploads.filter(
            parse_status=FinalResultsCimsVerification.PARSE_PARSED
        ).count(),
        "missing_section_count": len(package_missing_sections(package)),
        "mismatch_count": summary.get("mismatch_count", 0),
        "status": package.status,
    }


def _submit_audit_payload(
    package: FinalResultsCimsVerificationPackage,
    *,
    actor,
) -> dict:
    summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
    return {
        "offering_id": package.offering_id,
        "package_id": package.pk,
        "handler_id": package.handler_id,
        "assigned_sections": list(package.assigned_sections_json or []),
        "branch": offering_delivery_branch(package.offering),
        "uploaded_pdf_count": package.uploads.filter(
            parse_status=FinalResultsCimsVerification.PARSE_PARSED
        ).count(),
        "matched_count": summary.get("matched_count", 0),
        "mismatch_count": summary.get("mismatch_count", 0),
        "submitted_by_id": getattr(actor, "id", None),
        "status": package.status,
    }


def _package_ready_for_ac_head_submit(package: FinalResultsCimsVerificationPackage) -> bool:
    offering = package.offering
    if offering.approval_status != FinalResultsOffering.APPROVAL_APPROVED:
        return False
    if package.status != FinalResultsCimsVerificationPackage.STATUS_MATCHED:
        return False
    if package.status == FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD:
        return False
    summary = package.comparison_summary_json if isinstance(package.comparison_summary_json, dict) else {}
    if not summary.get("can_submit_to_ac_head"):
        return False
    if summary.get("missing_sections"):
        return False
    if summary.get("mismatch_count", 0) != 0:
        return False
    return True


@transaction.atomic
def submit_cims_package_to_ac_head(
    package: FinalResultsCimsVerificationPackage,
    actor,
) -> FinalResultsCimsVerificationPackage:
    """
    Submit a matched handler package to AC Head and freeze comparison evidence.
    """
    from apps.final_results.services import audit_final_results_offering

    package = FinalResultsCimsVerificationPackage.objects.select_for_update().select_related(
        "offering",
        "handler",
    ).get(pk=package.pk)

    if not _package_ready_for_ac_head_submit(package):
        raise ValueError("This CIMS verification package cannot be submitted to AC Head.")

    package.status = FinalResultsCimsVerificationPackage.STATUS_SUBMITTED_TO_AC_HEAD
    package.submitted_to_ac_head_by = actor
    package.submitted_to_ac_head_at = timezone.now()
    package.save(
        update_fields=[
            "status",
            "submitted_to_ac_head_by",
            "submitted_to_ac_head_at",
            "updated_at",
        ]
    )

    audit_final_results_offering(
        actor,
        "FINAL_RESULTS_CIMS_PACKAGE_SUBMITTED_TO_AC_HEAD",
        package.offering,
        after=_submit_audit_payload(package, actor=actor),
    )
    return package


def upload_cims_pdf_to_package(
    *,
    package: FinalResultsCimsVerificationPackage,
    pdf_file,
    uploaded_by,
    actor=None,
) -> tuple[FinalResultsCimsVerification, FinalResultsCimsVerificationPackage]:
    """
    Store a CIMS PDF on a handler package, parse it, refresh comparison, and audit.
    """
    from apps.artifacts.models import Artifact
    from apps.final_results.cims_mark_list_pdf import parse_cims_mark_list_pdf
    from apps.final_results.cims_verification import CIMS_ARTIFACT_TYPE
    from apps.final_results.services import audit_final_results_offering

    offering = package.offering
    pdf_bytes = pdf_file.read()
    if hasattr(pdf_file, "seek"):
        pdf_file.seek(0)

    artifact = Artifact.objects.create(
        artifact_type=CIMS_ARTIFACT_TYPE,
        workflow=offering.workflow,
        uploaded_by=uploaded_by,
        file=pdf_file,
        original_name=getattr(pdf_file, "name", "") or "cims_marks.pdf",
        metadata={
            "final_results_offering_id": offering.pk,
            "final_results_cims_package_id": package.pk,
        },
    )

    upload = FinalResultsCimsVerification.objects.create(
        package=package,
        offering=offering,
        uploaded_artifact=artifact,
        uploaded_by=uploaded_by,
        status=FinalResultsCimsVerification.STATUS_UPLOADED_PENDING_REVIEW,
        parse_status=FinalResultsCimsVerification.PARSE_PENDING,
    )
    artifact.metadata = {
        **(artifact.metadata or {}),
        "final_results_cims_verification_id": upload.pk,
    }
    artifact.save(update_fields=["metadata"])

    audit_actor = actor or uploaded_by
    audit_final_results_offering(
        audit_actor,
        "FINAL_RESULTS_CIMS_PDF_UPLOADED",
        offering,
        after=_audit_package_payload(package, upload=upload),
    )

    try:
        parsed = parse_cims_mark_list_pdf(pdf_bytes)
        metadata = parsed.get("metadata") or {}
        upload.parsed_section = str(metadata.get("section") or "")
        upload.extracted_summary_json = _json_safe({
            **metadata,
            "warnings": parsed.get("warnings") or [],
            "parse_method": parsed.get("parse_method") or "table",
        })
        upload.extracted_rows_json = _json_safe(parsed.get("rows") or [])
        upload.parse_status = FinalResultsCimsVerification.PARSE_PARSED
        upload.parse_error = ""
        upload.save(
            update_fields=[
                "parsed_section",
                "extracted_summary_json",
                "extracted_rows_json",
                "parse_status",
                "parse_error",
            ]
        )
        audit_final_results_offering(
            audit_actor,
            "FINAL_RESULTS_CIMS_PARSED",
            offering,
            after=_audit_package_payload(package, upload=upload),
        )
    except ValueError as exc:
        upload.parse_status = FinalResultsCimsVerification.PARSE_FAILED
        upload.parse_error = str(exc)
        upload.extracted_summary_json = {"parse_error": str(exc)}
        upload.extracted_rows_json = []
        upload.save(
            update_fields=[
                "parse_status",
                "parse_error",
                "extracted_summary_json",
                "extracted_rows_json",
            ]
        )
        audit_final_results_offering(
            audit_actor,
            "FINAL_RESULTS_CIMS_PARSE_FAILED",
            offering,
            after={
                **_audit_package_payload(package, upload=upload),
                "parse_error": str(exc),
            },
        )

    package = refresh_cims_package_comparison(package)
    audit_final_results_offering(
        audit_actor,
        "FINAL_RESULTS_CIMS_COMPARISON_COMPLETED",
        offering,
        after=_audit_package_payload(package, upload=upload),
    )
    return upload, package
