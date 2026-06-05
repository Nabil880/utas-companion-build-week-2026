"""
Advisory Audit sample check display, legacy normalization, and registrar manual corrections.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.workflows.models import AuditLog

from .advisory_audit_checks import CHECK_KEYS, _check_g_withdrawal
from .models import AdvisoryAuditAdvisorRow, AdvisoryAuditSampleRow, AdvisingStudentProfile

META_KEY = "_meta"
CHECK_SOURCE_SYSTEM = "system"
CHECK_SOURCE_MANUAL = "registrar_manual_correction"

A_ALLOWED_VALUES = frozenset({"OK", "Review", "Missing", "Partial", "—"})
EFG_ALLOWED_VALUES = frozenset({"Yes", "No", "NA", "Review"})
BCD_EXTRA = frozenset({"Missing", "—", ""})

_LEGACY_G_VALUE_TOKENS = frozenset({"LIMITED", "NO"})
_LEGACY_G_REMARK_PHRASES = (
    "not allowed",
    "limited",
    "withdrawal not indicated",
    "withdrawal may be available",
    "withdrawal advising action exists",
    "withdrawal allowance",
    "policy evaluation",
)


def checks_mapping(checks_json: dict | None) -> dict[str, dict]:
    """Return A–G check dicts only (exclude ``_meta``)."""
    raw = checks_json or {}
    return {key: dict(raw.get(key) or {}) for key in CHECK_KEYS}


def _is_legacy_g_check(check: dict | None) -> bool:
    value = str((check or {}).get("value") or "").strip().upper()
    remark = str((check or {}).get("remark") or "").strip().lower()
    if value in _LEGACY_G_VALUE_TOKENS:
        return True
    if value == "YES" and "advising action" in remark:
        return True
    return any(phrase in remark for phrase in _LEGACY_G_REMARK_PHRASES)


def normalize_g_check_display(
    check: dict | None,
    *,
    profile: AdvisingStudentProfile | None = None,
) -> dict[str, str]:
    if not _is_legacy_g_check(check):
        return {
            "value": str((check or {}).get("value") or "").strip() or "—",
            "remark": str((check or {}).get("remark") or "").strip(),
        }
    if profile is not None:
        return dict(_check_g_withdrawal(profile))
    return {
        "value": "Review",
        "remark": (
            "Legacy withdrawal allowance wording was replaced for display. "
            "Withdrawal-form evidence is not yet available in the system."
        ),
    }


def normalize_check_display(
    key: str,
    check: dict | None,
    *,
    profile: AdvisingStudentProfile | None = None,
) -> dict[str, str]:
    if key == "G":
        return normalize_g_check_display(check, profile=profile)
    return {
        "value": str((check or {}).get("value") or "").strip() or "—",
        "remark": str((check or {}).get("remark") or "").strip(),
    }


def effective_check_display(
    key: str,
    check: dict | None,
    *,
    profile: AdvisingStudentProfile | None = None,
) -> dict[str, str]:
    """Display/export value: manual registrar fields when set, with G legacy normalization."""
    chk = dict(check or {})
    value = chk.get("value")
    remark = chk.get("remark")
    if chk.get("manual_value") is not None:
        value = chk.get("manual_value")
    if chk.get("manual_remark") is not None:
        remark = chk.get("manual_remark")
    merged = {"value": value, "remark": remark}
    return normalize_check_display(key, merged, profile=profile)


def effective_checks_for_display(
    checks_json: dict | None,
    *,
    profile: AdvisingStudentProfile | None = None,
) -> dict[str, dict[str, str]]:
    mapping = checks_mapping(checks_json)
    return {
        key: effective_check_display(key, mapping.get(key), profile=profile)
        for key in CHECK_KEYS
    }


def sample_row_remarks(checks_json: dict | None) -> str:
    meta = (checks_json or {}).get(META_KEY) or {}
    return str(meta.get("row_remarks") or "").strip()


def registrar_may_edit_sample_checks(row: AdvisoryAuditAdvisorRow) -> bool:
    return row.status in (
        AdvisoryAuditAdvisorRow.STATUS_REVIEW_READY,
        AdvisoryAuditAdvisorRow.STATUS_RETURNED_BY_ADVISOR,
    )


def _validate_check_value(key: str, value: str) -> str:
    cleaned = (value or "").strip()
    if key == "A":
        if cleaned not in A_ALLOWED_VALUES:
            raise ValueError(f"Invalid value for A Transcript: {cleaned!r}")
        return cleaned
    if key in ("E", "F", "G"):
        if cleaned not in EFG_ALLOWED_VALUES:
            raise ValueError(f"Invalid value for {key}: {cleaned!r}")
        return cleaned
    if cleaned in BCD_EXTRA or re.fullmatch(r"-?\d{1,3}", cleaned):
        return cleaned
    raise ValueError(f"Invalid value for {key}: {cleaned!r}")


def _validate_remark(remark: str) -> str:
    text = (remark or "").strip()
    if len(text) > 500:
        raise ValueError("Remark must be 500 characters or fewer.")
    if "<" in text or ">" in text:
        raise ValueError("Remarks cannot contain HTML.")
    return text


@transaction.atomic
def apply_manual_sample_correction(
    *,
    sample: AdvisoryAuditSampleRow,
    actor,
    check_fields: dict[str, dict[str, str]],
    row_remarks: str = "",
) -> list[str]:
    row = (
        AdvisoryAuditAdvisorRow.objects.select_for_update()
        .select_related("run")
        .get(pk=sample.advisor_row_id)
    )
    if not registrar_may_edit_sample_checks(row):
        raise PermissionError("Sample checks cannot be edited in the current status.")

    stored = copy.deepcopy(sample.checks_json or {})
    changed: list[str] = []
    for key in CHECK_KEYS:
        incoming = check_fields.get(key) or {}
        new_value = _validate_check_value(key, incoming.get("value", ""))
        new_remark = _validate_remark(incoming.get("remark", ""))
        chk = dict(stored.get(key) or {})
        prior_value = str(chk.get("manual_value", chk.get("value", "")) or "").strip()
        prior_remark = str(chk.get("manual_remark", chk.get("remark", "")) or "").strip()
        if new_value == prior_value and new_remark == prior_remark:
            continue
        if CHECK_SOURCE_SYSTEM not in chk:
            chk[CHECK_SOURCE_SYSTEM] = {
                "value": chk.get("value", ""),
                "remark": chk.get("remark", ""),
            }
        chk["manual_value"] = new_value
        chk["manual_remark"] = new_remark
        chk["value"] = new_value
        chk["remark"] = new_remark
        stored[key] = chk
        changed.append(key)

    meta = dict(stored.get(META_KEY) or {})
    new_row_remarks = _validate_remark(row_remarks)
    if new_row_remarks != str(meta.get("row_remarks") or "").strip():
        meta["row_remarks"] = new_row_remarks
        changed.append("row_remarks")
    manual_meta = {
        "edited_by_id": actor.pk,
        "edited_at": timezone.now().isoformat(),
        "source": CHECK_SOURCE_MANUAL,
    }
    meta["manual_correction"] = manual_meta
    stored[META_KEY] = meta

    if not changed:
        return []

    sample.checks_json = stored
    sample.save(update_fields=["checks_json"])

    AuditLog.objects.create(
        actor=actor,
        action="ADVISORY_AUDIT_SAMPLE_CORRECTED",
        entity_type="AdvisoryAuditRun",
        entity_id=str(row.run_id),
        before=None,
        after={
            "run_id": row.run_id,
            "advisor_row_id": row.pk,
            "sample_row_id": sample.pk,
            "student_id": sample.student_id,
            "changed_fields": changed,
            "scope_unit": row.run.scope_unit,
        },
    )
    return changed


def log_advisory_audit_sample_corrected_once(**kwargs) -> None:
    """Alias for tests; logging happens inside ``apply_manual_sample_correction``."""
    return None
