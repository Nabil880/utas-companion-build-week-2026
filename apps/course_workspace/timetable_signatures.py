"""Staff Timetable signature capture helpers (COURSE-WORKSPACE-H2B-H)."""

from __future__ import annotations

import base64

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile

from apps.course_workspace.timetable_constants import (
    STAFF_TIMETABLE_SIGNATURE_INVALID_MESSAGE,
    STAFF_TIMETABLE_SIGNATURE_MAX_BYTES,
    STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE,
)

_ALLOWED_EXTS = frozenset({"png", "jpeg", "jpg"})


def _sniff_image_ext(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    return None


def decode_signature_payload(
    *,
    uploaded_file=None,
    signature_data: str | None = None,
    field_name: str = "signature",
) -> ContentFile:
    """
    Build a PNG/JPEG ContentFile from upload or canvas data-URL / base64.

    Raises ValidationError when missing/invalid/oversized.
    """
    if uploaded_file is not None:
        try:
            data = uploaded_file.read()
        except Exception as exc:
            raise ValidationError(STAFF_TIMETABLE_SIGNATURE_INVALID_MESSAGE) from exc
        if hasattr(uploaded_file, "seek"):
            try:
                uploaded_file.seek(0)
            except Exception:
                pass
        name = getattr(uploaded_file, "name", "") or f"{field_name}.png"
    else:
        raw = (signature_data or "").strip()
        if not raw:
            raise ValidationError(STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE)
        if raw.startswith("data:image/"):
            header, _, payload = raw.partition(",")
            raw = payload
            header_l = header.lower()
            if (
                "png" not in header_l
                and "jpeg" not in header_l
                and "jpg" not in header_l
            ):
                raise ValidationError(STAFF_TIMETABLE_SIGNATURE_INVALID_MESSAGE)
        try:
            data = base64.b64decode(raw, validate=False)
        except Exception as exc:
            raise ValidationError(STAFF_TIMETABLE_SIGNATURE_INVALID_MESSAGE) from exc
        name = f"{field_name}.png"

    if not data or len(data) < 32:
        raise ValidationError(STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE)
    if len(data) > STAFF_TIMETABLE_SIGNATURE_MAX_BYTES:
        raise ValidationError(
            f"Signature image must be at most "
            f"{STAFF_TIMETABLE_SIGNATURE_MAX_BYTES // (1024 * 1024)} MB."
        )
    ext = _sniff_image_ext(data)
    if ext not in _ALLOWED_EXTS:
        raise ValidationError(STAFF_TIMETABLE_SIGNATURE_INVALID_MESSAGE)
    fname = f"{field_name}.{ext}"
    if "." in name:
        base = name.rsplit(".", 1)[0]
        fname = f"{base}.{ext}"
    return ContentFile(data, name=fname)


def signature_file_from_request(request, *, field_name: str = "signature") -> ContentFile:
    """Prefer uploaded file ``signature``; else canvas ``signature_data``."""
    uploaded = request.FILES.get(field_name) or request.FILES.get("signature")
    raw = (request.POST.get("signature_data") or "").strip()
    if not uploaded and not raw:
        raise ValidationError(STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE)
    return decode_signature_payload(
        uploaded_file=uploaded,
        signature_data=raw if not uploaded else None,
        field_name=field_name,
    )


def read_signature_bytes(field) -> bytes | None:
    """Read ImageField bytes if present."""
    if not field:
        return None
    try:
        field.open("rb")
        data = field.read()
        field.close()
    except Exception:
        return None
    return data or None


def clear_timetable_signatures(timetable) -> None:
    """Clear staff and PC signature fields/files on a working revision (no save)."""
    if timetable.staff_signature:
        try:
            timetable.staff_signature.delete(save=False)
        except Exception:
            pass
    if timetable.pc_signature:
        try:
            timetable.pc_signature.delete(save=False)
        except Exception:
            pass
    timetable.staff_signature = None
    timetable.staff_signed_at = None
    timetable.staff_signature_uploaded_by = None
    timetable.pc_signature = None
    timetable.pc_signed_at = None
    timetable.pc_signature_uploaded_by = None
