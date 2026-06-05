"""Capture approval signatures from multipart file upload or canvas (base64 data URL)."""

from __future__ import annotations

import base64
import re

from django.core.files.base import ContentFile

MAX_SIGNATURE_BYTES = 2 * 1024 * 1024


def attach_signature_from_request(request, offering, field_name: str) -> str | None:
    """
    Read signature from request.FILES['signature'] or POST['signature_data'] (data:image/png;base64,...).
    Assign to ``offering.<field_name>``. Returns an error message string or None on success.
    """
    uploaded = request.FILES.get("signature")
    data_url = (request.POST.get("signature_data") or "").strip()

    if uploaded and getattr(uploaded, "size", 0) > MAX_SIGNATURE_BYTES:
        return "Signature file is too large (max 2 MB)."

    def _replace_field(value):
        prev = getattr(offering, field_name)
        if prev:
            prev.delete(save=False)
        setattr(offering, field_name, value)

    if uploaded:
        _replace_field(uploaded)
        return None

    if data_url.startswith("data:image"):
        match = re.match(
            r"data:image/(png|jpeg|jpg);base64,(.+)",
            data_url,
            re.IGNORECASE | re.DOTALL,
        )
        if not match:
            return "Invalid signature image format. Use PNG or JPEG."
        try:
            raw = base64.b64decode(match.group(2))
        except Exception:
            return "Invalid signature encoding."
        if len(raw) > MAX_SIGNATURE_BYTES:
            return "Signature image is too large (max 2 MB)."
        ext = match.group(1).lower()
        if ext in ("jpeg", "jpg"):
            fname = "signature.jpg"
        else:
            fname = "signature.png"
        _replace_field(ContentFile(raw, name=fname))
        return None

    return "Draw your signature on the canvas or upload an image."
