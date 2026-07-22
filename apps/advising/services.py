from __future__ import annotations

import hashlib
import re
import zipfile
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
import json


def _truncate_chars(value, max_len: int) -> str:
    if value is None:
        return ""
    s = str(value).strip()
    return s if len(s) <= max_len else s[:max_len]


def _safe_client_basename(name: str, *, max_len: int = 255) -> str:
    """User-facing filename; DB fields like Artifact.original_name are varchar(255)."""
    if not name:
        return ""
    return _truncate_chars(Path(str(name).replace("\\", "/")).name, max_len)


def _safe_storage_filename(name: str, *, default: str = "file.bin", max_len: int = 120) -> str:
    """Short name for stored FileField path (upload_to + name must fit Artifact.file)."""
    base = _safe_client_basename(name, max_len=max_len)
    return base or default

import pdfplumber
from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.artifacts.models import Artifact

from .ai_cancel import AdvisingAIAborted
from .ai_services import generate_student_ai_bundle_with_meta
from .intake_services import apply_intake_classification_to_profile, normalize_dept_sem_label
from .models import AdvisingImportBatch, AdvisingStudentProfile, StudentCurrentRegistration
from .timetable_import import collapse_registration_courses, looks_like_timetable_pdf, parse_timetable_pdf_bytes, parse_timetable_pdf_text
from .transcript_import_validation import validate_transcript_semester_freshness


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    text_parts: list[str] = []
    with pdfplumber.open(BytesIO(pdf_bytes)) as pdf:
        for page in pdf.pages:
            text_parts.append(page.extract_text() or "")
    return "\n".join(part.strip() for part in text_parts if part and part.strip()).strip()


def _clean(value: str) -> str:
    return " ".join((value or "").replace("\u00a0", " ").split()).strip()


# UTAS-style numbers: 99J90018, 99J90014, 99S90022, 99S90001 (2–3 digit branch + letter + digits).
_UTAS_STUDENT_ID_RE = re.compile(r"^\d{2,3}[A-Z]\d{4,8}$")


def is_valid_utas_student_id(value: str) -> bool:
    s = _clean(value or "").upper()
    if not s or len(s) > 32:
        return False
    return bool(_UTAS_STUDENT_ID_RE.match(s))


def _extract_student_id_from_filename(name: str) -> str:
    """Recover ID from e.g. ``StudentTranscriptDetReport 99S90001.pdf`` when PDF text is sparse."""
    stem = _safe_client_basename(name) or ""
    if not stem:
        return ""
    stem_no_ext = stem.rsplit(".", 1)[0] if "." in stem else stem
    token_re = re.compile(r"\b(\d{2,3}[A-Za-z]\d{4,8})\b")
    for m in token_re.finditer(stem_no_ext):
        cand = _clean(m.group(1)).upper()
        if is_valid_utas_student_id(cand):
            return cand
    return ""


def _extract_student_id(text: str) -> str:
    """Prefer transcript-style labels; avoid matching ``ID`` in roster tables (e.g. ``ID StudentNameEn``)."""
    patterns = (
        r"Student\s*(?:No|Number)\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
        r"Student\s*ID\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
        r"Student\s*Number\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
        r"Registration\s*(?:No|Number|#)?\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
        r"(?:ID\s*NO|ID\s*Number)\s*[:\-]?\s*([A-Za-z0-9\-\/]+)",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if match:
            cand = _clean(match.group(1)).upper()
            if is_valid_utas_student_id(cand):
                return cand
    match = re.search(r"\bID\s*[:\-]?\s*([A-Za-z0-9\-\/]+)", text, flags=re.IGNORECASE | re.MULTILINE)
    if match:
        cand = _clean(match.group(1)).upper()
        if is_valid_utas_student_id(cand):
            return cand
    # Detailed / columnar PDFs often repeat the number without a matching label.
    token_re = re.compile(r"\b(\d{2,3}[A-Za-z]\d{4,8})\b")
    head = (text or "")[:16000]
    for m in token_re.finditer(head):
        cand = _clean(m.group(1)).upper()
        if is_valid_utas_student_id(cand):
            return cand
    return ""


def _extract_dept_sem(text: str) -> str:
    """Dept Sem column / label from transcript or report text."""
    m = re.search(r"Dept\s*Sem(?:ester)?\s*[:\-]?\s*([^\n]+)", text, flags=re.IGNORECASE)
    if m:
        raw = _clean(m.group(1))
        tm = re.search(
            r"(20\d{2}\s+(?:Fall|Spring|Summer)|(?:Fall|Spring|Summer)\s+20\d{2})",
            raw,
            flags=re.IGNORECASE,
        )
        if tm:
            return _clean(tm.group(1))
        return raw
    tm = re.search(
        r"(20\d{2}\s+(?:Fall|Spring|Summer)|(?:Fall|Spring|Summer)\s+20\d{2})",
        text,
        flags=re.IGNORECASE,
    )
    if tm:
        return _clean(tm.group(1))
    # Legacy UTAS layout: "2021 - 2022( Semester 1 )" (no Spring/Fall label)
    legacy_terms = re.findall(
        r"\b(20\d{2}\s*-\s*20\d{2}\s*\(\s*Semester\s*\d+\s*\))",
        text,
        flags=re.IGNORECASE,
    )
    if legacy_terms:
        return _clean(legacy_terms[0])
    return ""


def _looks_like_advisee_roster(text: str) -> bool:
    lower = (text or "").lower()
    if "my advisee report" in lower:
        return True
    if "advisee" in lower and "report" in lower:
        return True
    if "dept sem" in lower and "student no" in lower:
        return True
    return False


def _dept_sem_from_parts(backward: str, forward: str) -> str:
    """Dept Sem from text *before* and *after* a student ID match.

    Only searching *after* the ID avoids grabbing the previous row's ``2023 Fall``. Skipping
    ``ID@`` matches avoids the email fragment. Split ``2020`` / ``Summer`` pairs use a short
    backward slice plus forward text.

    Forward search is capped (~880 chars) so we do not pair with the next student's Dept Sem.
    """
    term_re = re.compile(
        r"(20\d{2}\s+(?:Fall|Spring|Summer)|(?:Fall|Spring|Summer)\s+20\d{2})",
        flags=re.IGNORECASE,
    )
    # Tight window: pdfplumber often stacks the next student's ``2022 Fall`` ~450 chars out,
    # before ``Summer`` from the *current* row (see MyAdvisee PDF samples).
    row_fwd = forward[:420] if forward else ""

    # Year on the email / previous physical line only (last ~140 chars), then season in this row.
    # Avoids pairing a *prior* student's ``2023`` in the backward window with this row's ``Fall``.
    if backward and row_fwd:
        years = list(re.finditer(r"\b(20\d{2})\b", backward[-140:]))
        if years:
            y = years[-1].group(1)
            sm = re.search(r"\b(Fall|Spring|Summer)\b", row_fwd, re.IGNORECASE)
            if sm:
                pair = f"{y} {sm.group(1)}"
                norm = normalize_dept_sem_label(pair)
                if norm:
                    return norm

    if row_fwd:
        m = term_re.search(row_fwd)
        if m:
            cand = _clean(m.group(0))
            return normalize_dept_sem_label(cand) or cand

    if row_fwd:
        for ym in re.finditer(r"\b(20\d{2})\b", row_fwd):
            tail = row_fwd[ym.end() : ym.end() + 700]
            sm = re.search(r"\b(Fall|Spring|Summer)\b", tail, re.IGNORECASE)
            if sm:
                pair = f"{ym.group(1)} {sm.group(1)}"
                norm = normalize_dept_sem_label(pair)
                if norm:
                    return norm
        for sm in re.finditer(r"\b(Fall|Spring|Summer)\b", row_fwd, re.IGNORECASE):
            tail = row_fwd[sm.end() : sm.end() + 180]
            ym = re.search(r"\b(20\d{2})\b", tail)
            if ym:
                pair = f"{sm.group(1)} {ym.group(1)}"
                norm = normalize_dept_sem_label(pair)
                if norm:
                    return norm
    return ""


def _build_dept_sem_map_from_roster_text(text: str) -> dict[str, str]:
    """Map student_id -> Dept Sem label from My Advisee exports."""
    out: dict[str, str] = {}
    cleaned = (text or "").replace("\r\n", "\n")
    for m in re.finditer(r"\b(\d{2,3}[A-Za-z]\d{4,8})\b", cleaned):
        sid = _clean(m.group(1)).upper()
        if not is_valid_utas_student_id(sid):
            continue
        if cleaned[m.end() : m.end() + 1] == "@":
            continue
        backward = cleaned[max(0, m.start() - 260) : m.start()]
        forward = cleaned[m.end() : m.end() + 2400]
        raw = _dept_sem_from_parts(backward, forward)
        if raw and sid not in out:
            out[sid] = raw
    return out


def _merge_dept_sem_map(target: dict[str, str], text: str) -> None:
    for sid, raw in _build_dept_sem_map_from_roster_text(text).items():
        target[sid] = raw


def _raw_dept_sem_for_intake(
    student_id: str,
    parsed_dept_sem: str,
    dept_sem_by_student: dict[str, str],
    am: dict,
) -> str:
    """Prefer transcript Dept Sem; else My Advisee roster map; else metrics row ``advisee_dept_sem``."""
    raw_dept = (parsed_dept_sem or "").strip() or (dept_sem_by_student.get(student_id) or "").strip()
    adv_sem = (am.get("advisee_dept_sem") or "").strip()
    if adv_sem:
        if not raw_dept:
            raw_dept = adv_sem
        elif not normalize_dept_sem_label(raw_dept) and normalize_dept_sem_label(adv_sem):
            raw_dept = adv_sem
    return raw_dept


# --- My Advisee Report (PDF) column layout & profile mapping -----------------------------
# The export repeats a header block; pdfplumber merges cells into reading order. We parse
# the dense numeric row that contains ``YYYY Fall|Spring|Summer`` on one line.
#
# Report headers (typical):
#   Row A: Status | Total | Total | Sem | Acu | Lvl | Fdl4 | Ielts   (short labels)
#   Row B: Student No | StudentNameEn | StudentNameAr | Gender | Email | Mobile No |
#          Level | Dept Sem | Eligibility | Probation
#   Row C: Code | Adv | Reg | Gpa | Gpa | Gpa | Mark | Mark
#
# Semantic mapping (Row C under Row A):
#   - Adv / Reg  -> total_advised_current_sem, total_registered_current_sem
#   - Sem / Acu / Lvl GPA -> semester_gpa, cumulative_gpa, level_gpa (mirrors report when present)
#   - Fdl4 / Ielts Mark -> fdl4_score, ielts_score
#   - Dept Sem (with year+term) -> intake / dept_entry (via normalize_dept_sem_label) + advisee_dept_sem
#
# Also captured from the same text window when possible:
#   - ``studentid@utas....om`` -> utas_email
#   - 8-digit mobile after STD/OJT -> mobile_number
#   - Male/Female -> source_freshness_json.advisee_gender (no DB column on profile)
#   - STD / OJT -> source_freshness_json.advisee_contact_type (email delivery / placement; not status_code)
#   - Trailing Bachelor | Diploma | Advanced Diploma on the marks line -> academic_level / level
#     only if the transcript did not already supply a level string.
#
# Not reliably available from text extraction (columns scrambled or absent in extract):
#   - StudentNameAr, Eligibility text, Probation text as separate fields (use transcript + rules).
#   - unit (no column in this export)
#
# Model fields that are NOT filled from this report alone: analysis_*, transcript_summary_json
# (from transcripts), advisor FK, latest_* artifacts, intake_regime (computed), etc.
# -----------------------------------------------------------------------------------------

# My Advisee roster table (pdfplumber): Dept Sem, two count columns, three GPAs, FDL4 mark, IELTS band.
#
# Real-world extracts include:
# - GPA values sometimes rendered as integers (e.g. "2" not "2.00")
# - Dept Sem split across lines ("2020" then "Summer 5 5 ...")
_MY_ADVISEE_METRICS_ROW_RE = re.compile(
    r"(20\d{2}\s+(?:Fall|Spring|Summer))\s+"
    r"(\d+)\s+(\d+)\s+"
    r"(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+"
    r"(\d+(?:\.\d+)?)(?:\s+(\d+(?:\.\d+)?))?",
    re.IGNORECASE,
)


def _coerce_fdl4_ielts_from_row_groups(g7: str, g8: str | None) -> tuple[Decimal | None, Decimal | None]:
    """FDL4 is typically 0–100; IELTS band 0–9.5. Single trailing value is usually FDL4 only."""
    try:
        a = Decimal(g7) if g7 is not None else None
    except (InvalidOperation, TypeError):
        a = None
    try:
        b = Decimal(g8) if g8 else None
    except (InvalidOperation, TypeError):
        b = None
    if a is None:
        return None, None
    if b is None:
        if a <= Decimal("9.5"):
            return None, a
        return a, None
    if a > Decimal("15") and b <= Decimal("9.5"):
        return a, b
    if b > Decimal("15") and a <= Decimal("9.5"):
        return b, a
    return a, b


def _parse_my_advisee_metrics_window(window: str, student_id: str) -> dict:
    """Parse one My Advisee data row from text following a student number (same line as marks)."""
    sid = student_id.upper()
    lines = window.split("\n")
    data_line = ""
    # Prefer a full "YYYY Term ..." line; fall back to a split "YYYY" + "Term ..." pair.
    for idx, line in enumerate(lines):
        if re.search(r"20\d{2}\s+(?:Fall|Spring|Summer)", line, flags=re.IGNORECASE):
            data_line = line
            break
        sm = re.search(r"^\s*(Fall|Spring|Summer)\b", line, flags=re.IGNORECASE)
        if sm and idx > 0:
            ym = re.search(r"\b(20\d{2})\b", lines[idx - 1])
            if ym:
                data_line = f"{ym.group(1)} {line}".strip()
                break
    if not data_line:
        return {}
    m = _MY_ADVISEE_METRICS_ROW_RE.search(data_line)
    if not m:
        return {}
    fdl4, ielts = _coerce_fdl4_ielts_from_row_groups(m.group(7), m.group(8))
    adv_raw, reg_raw = m.group(2), m.group(3)
    try:
        adv = int(adv_raw) if adv_raw.isdigit() else None
    except ValueError:
        adv = None
    try:
        reg = int(reg_raw) if reg_raw.isdigit() else None
    except ValueError:
        reg = None
    result = {
        "advisee_dept_sem": _clean(m.group(1)),
        "total_advised_current_sem": adv,
        "total_registered_current_sem": reg,
        "advisee_gpa_sem": _decimal_or_none(m.group(4)),
        "advisee_gpa_acu": _decimal_or_none(m.group(5)),
        "advisee_gpa_lvl": _decimal_or_none(m.group(6)),
        "fdl4_score": fdl4,
        "ielts_score": ielts,
    }
    # Gender / status code / mobile are often outside the numeric marks line.
    gm = re.search(r"\b(Male|Female)\b", window, flags=re.IGNORECASE)
    if gm:
        result["gender_advisee"] = gm.group(1).title()
    cm = re.search(r"\b(STD|OJT)\b", window, flags=re.IGNORECASE)
    if cm:
        # In the MyAdvisee report this is the "Status Code" column (commonly STD/OJT).
        result["status_code"] = cm.group(1).upper()
        result["contact_type"] = cm.group(1).upper()
    mob = re.search(r"\b(\d{8})\b", window)
    if mob:
        result["mobile_number"] = mob.group(1)
    lm = re.search(r"\b(Advanced\s+Diploma|Bachelor|Diploma)\s*$", data_line.strip(), flags=re.IGNORECASE)
    if lm:
        result["academic_level_hint"] = _clean(lm.group(1))
    em = re.search(rf"(?i){re.escape(sid)}@utas[\w.-]*\.(?:edu\.)?om\b", window)
    if em:
        result["utas_email"] = _truncate_chars(_clean(em.group(0)).lower(), 254)
    return result


def _build_my_advisee_metrics_map(text: str) -> dict[str, dict]:
    """Map student_id -> metrics parsed from My Advisee report text. Later rows overwrite earlier ones."""
    out: dict[str, dict] = {}
    cleaned = (text or "").replace("\r\n", "\n")
    for m in re.finditer(r"\b(\d{2,3}[A-Za-z]\d{4,8})\b", cleaned):
        sid = _clean(m.group(1)).upper()
        if not is_valid_utas_student_id(sid):
            continue
        if cleaned[m.end() : m.end() + 1] == "@":
            continue
        window = cleaned[m.start() : m.start() + 900]
        parsed = _parse_my_advisee_metrics_window(window, sid)
        if parsed:
            out[sid] = parsed
    return out


def _merge_my_advisee_metrics_map(target: dict[str, dict], text: str) -> None:
    for sid, payload in _build_my_advisee_metrics_map(text).items():
        target[sid] = payload


def _extract_advisee_roster_student_ids(text: str) -> set[str]:
    """Student numbers appearing in a My Advisee export (same token rules as metrics/dept-sem maps)."""
    out: set[str] = set()
    cleaned = (text or "").replace("\r\n", "\n")
    for m in re.finditer(r"\b(\d{2,3}[A-Za-z]\d{4,8})\b", cleaned):
        sid = _clean(m.group(1)).upper()
        if not is_valid_utas_student_id(sid):
            continue
        if cleaned[m.end() : m.end() + 1] == "@":
            continue
        out.add(sid)
    return out


def _decode_zip_text(raw: bytes) -> str:
    for enc in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _first_match(text: str, patterns: list[str]) -> str:
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if match:
            return _clean(match.group(1))
    return ""


def _last_match(text: str, patterns: list[str]) -> str:
    for pattern in patterns:
        matches = re.findall(pattern, text, flags=re.IGNORECASE | re.MULTILINE)
        if matches:
            last = matches[-1]
            if isinstance(last, tuple):
                for item in last:
                    cleaned = _clean(item)
                    if cleaned:
                        return cleaned
            else:
                return _clean(last)
    return ""


def _decimal_or_none(value: str) -> Decimal | None:
    if not value:
        return None
    try:
        return Decimal(value)
    except (InvalidOperation, ValueError):
        return None


def _header_lines(text: str) -> list[str]:
    return [_clean(line) for line in (text or "").splitlines() if _clean(line)]


def _extract_name_and_specialization(text: str, lines: list[str], fallback_name: str) -> tuple[str, str]:
    direct_matches = re.findall(
        r"Student Name[ \t]*:[ \t]*(.*?)[ \t]*Specialization[ \t]*:[ \t]*(.*)",
        text,
        flags=re.IGNORECASE,
    )
    for raw_name, raw_spec in direct_matches:
        name = _clean(raw_name)
        spec = _clean(raw_spec)
        if name and spec:
            return name, spec

    gender_idx = next((idx for idx, line in enumerate(lines) if line.lower().startswith("gender :")), len(lines))
    student_no_idx = next((idx for idx, line in enumerate(lines) if line.lower().startswith("student no :")), -1)
    name_line_idx = next((idx for idx, line in enumerate(lines) if "student name :" in line.lower()), -1)

    spec = ""
    if name_line_idx >= 0:
        line = lines[name_line_idx]
        after_name = re.split(r"student name\s*:", line, maxsplit=1, flags=re.IGNORECASE)[-1]
        if "specialization" in after_name.lower():
            parts = re.split(r"specialization\s*:", after_name, maxsplit=1, flags=re.IGNORECASE)
            name_inline = _clean(parts[0])
            spec = _clean(parts[1] if len(parts) > 1 else "")
        else:
            name_inline = _clean(after_name)
        if name_inline:
            return name_inline, spec

    candidates: list[str] = []
    start = student_no_idx + 1 if student_no_idx >= 0 else 0
    for idx in range(start, min(gender_idx, len(lines))):
        line = lines[idx]
        lower = line.lower()
        if lower.startswith("student no :"):
            continue
        if lower.startswith("gender :"):
            continue
        if lower.startswith("probation :"):
            continue
        if "specialization :" in lower:
            spec_part = re.split(r"specialization\s*:", line, maxsplit=1, flags=re.IGNORECASE)[-1]
            spec = spec or _clean(spec_part)
            line = re.split(r"student name\s*:", line, maxsplit=1, flags=re.IGNORECASE)[-1]
            line = re.split(r"specialization\s*:", line, maxsplit=1, flags=re.IGNORECASE)[0]
            line = _clean(line)
            if not line:
                continue
        if lower.startswith("student transcript") or line.startswith("Page "):
            continue
        if "university of technology" in lower or "(muscat branch)" in lower:
            continue
        if lower.startswith("diploma") or lower.startswith("advanced diploma") or lower.startswith("bachelor"):
            continue
        if re.match(r"^\d{4}\s*-\s*\d{4}\s*\(", line):
            continue
        candidates.append(line)
    name = _clean(" ".join(candidates)) or _clean(fallback_name)
    return name, spec


def _extract_specialization_fallback(text: str) -> str:
    """Recover specialization when PDFs split the header across lines (classic vs detailed layouts).

    Repeated headers on later pages often contain ``Student Name : Specialization : Computer Engineering``
    with the name on adjacent lines; the inline name+spec regex then misses the program.
    """
    matches = list(re.finditer(r"Specialization\s*:\s*([^\n]+)", text, flags=re.IGNORECASE))
    junk = {"", "-", "—", "N/A"}
    candidates: list[str] = []
    for m in matches:
        v = _clean(m.group(1))
        if not v or v in junk:
            continue
        if re.fullmatch(r"Student\s+Name", v, flags=re.IGNORECASE):
            continue
        candidates.append(v)
    if not candidates:
        return ""
    # Prefer the last substantive value (later blocks are often complete; matches detailed report).
    for v in reversed(candidates):
        if any(ch.isalpha() for ch in v) and len(v) >= 3:
            return v
    return candidates[-1]


def _extract_level(text: str, lines: list[str]) -> str:
    heading_lines = [
        line for line in lines
        if line.lower().startswith(("diploma", "advanced diploma", "bachelor"))
    ]
    if heading_lines:
        return heading_lines[-1]
    return ""


def _extract_program(lines: list[str], specialization: str) -> str:
    if specialization:
        return specialization
    for line in lines:
        combined = re.search(r"Specialization\s*:\s*(.+)$", line, flags=re.IGNORECASE)
        if combined:
            cleaned = _clean(combined.group(1))
            if cleaned and "gender :" not in cleaned.lower() and "birth date :" not in cleaned.lower():
                return cleaned
        lower = line.lower()
        if not any(token in lower for token in ["program", "specialization", "major"]):
            continue
        if ":" not in line:
            continue
        label, value = line.split(":", 1)
        if not any(token in label.lower() for token in ["program", "specialization", "major"]):
            continue
        cleaned = _clean(value)
        if "gender :" in cleaned.lower() or "birth date :" in cleaned.lower():
            return ""
        return cleaned
    return ""


def _extract_birth_date(text: str) -> str:
    """DD-MM-YYYY; tolerates OCR noise like ``02EE-08-2001`` between day and month."""
    m = re.search(
        r"Birth\s+Date\s*:\s*([0-9]{1,2})\D+([0-9]{1,2})\D+([0-9]{4})",
        text,
        flags=re.IGNORECASE,
    )
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
        return f"{day:02d}-{month:02d}-{year}"
    return _first_match(
        text,
        [
            r"Birth Date\s*:\s*([0-9]{2}-[0-9]{2}-[0-9]{4})",
        ],
    )


def extract_latest_semester_label(text: str) -> str:
    """Latest semester in **document order** (last grades block): last ``Semester : …`` or legacy ``YYYY - YYYY ( Semester N )``."""
    best_pos = -1
    best_label = ""
    for m in re.finditer(r"Semester\s*:\s*([^\n]+)", text, flags=re.IGNORECASE):
        if m.start() >= best_pos:
            best_pos = m.start()
            best_label = _clean(m.group(1))
    for m in re.finditer(
        r"(\d{4}\s*-\s*\d{4}\s*\(\s*Semester\s*\d+\s*\))",
        text,
        flags=re.IGNORECASE,
    ):
        if m.start() >= best_pos:
            best_pos = m.start()
            best_label = _clean(m.group(1))
    return best_label


def _extract_latest_semester(text: str) -> str:
    return extract_latest_semester_label(text)


def _extract_level_gpa(text: str) -> Decimal | None:
    direct_level_gpa = _decimal_or_none(
        _last_match(
            text,
            [
                r"LCGPA\s*[:\-]?\s*([0-9]+(?:\.[0-9]+)?)",
                r"Level\s*(?:Cumulative\s*)?GPA\s*[:\-]?\s*([0-9]+(?:\.[0-9]+)?)",
            ],
        )
    )
    if direct_level_gpa is not None:
        return direct_level_gpa
    legacy_level_gpa = _decimal_or_none(
        _last_match(
            text,
            [
                r"Sem(?:ester)?\s*GPA\s*:\s*[0-9]+(?:\.[0-9]+)?\s+Cum\s*GPA\s*:\s*([0-9]+(?:\.[0-9]+)?)",
            ],
        )
    )
    return legacy_level_gpa


def parse_transcript_text(text: str, fallback_name: str = "") -> dict:
    lines = _header_lines(text)
    student_id = _extract_student_id(text)
    dept_sem = _extract_dept_sem(text)
    student_name, specialization = _extract_name_and_specialization(text, lines, fallback_name)
    if not specialization:
        specialization = _extract_specialization_fallback(text)
    cumulative_gpa = _decimal_or_none(
        _last_match(
            text,
            [
                r"(?:Overall\s*Cum\s*GPA|CGPA|Cumulative\s*GPA|Accumulated\s*GPA|Cum\s*GPA)\s*[:\-]?\s*([0-9]+(?:\.[0-9]+)?)",
            ],
        )
    )
    semester_gpa = _decimal_or_none(
        _last_match(
            text,
            [
                r"(?:SGPA|Semester\s*GPA|Sem(?:ester)?\s*GPA|Sem\s*GPA)\s*[:\-]?\s*([0-9]+(?:\.[0-9]+)?)",
            ],
        )
    )
    level_gpa = _extract_level_gpa(text)
    level = _extract_level(text, lines)
    department = _first_match(
        text,
        [
            r"Student No\s*:\s*[A-Za-z0-9\-\/]+\s*Department\s*:\s*([^\n]+)",
        ],
    )
    program = _extract_program(lines, specialization)
    academic_standing = _last_match(
        text,
        [
            r"(?:Academic\s*Standing|Standing)\s*[:\-]?\s*([^\n]+)",
            r"Semester Course Load Status\s*:\s*([^\n]+)",
        ],
    )
    gender = _first_match(
        text,
        [
            r"Gender\s*:\s*([^\n:]+?)(?:\s+Birth\s+Date\s*:|$)",
        ],
    )
    birth_date = _extract_birth_date(text)
    probation_label = ""
    load_statuses = re.findall(r"Semester Course Load Status\s*:\s*([^\n]+)", text, flags=re.IGNORECASE)
    if load_statuses:
        latest_status = _clean(load_statuses[-1])
        if latest_status and latest_status.lower() == "probation":
            probation_label = _extract_latest_semester(text) or "Probation"
    if not probation_label:
        probation_value = _first_match(
            text,
            [
                r"Probation\s*Status\s*:\s*([^\n]+)",
                r"Probation\s*:\s*([^\n]+)",
            ],
        )
        if probation_value and not re.match(r"^\d{4}\s*-\s*\d{4}\s*\(", probation_value):
            probation_label = probation_value
    probation_text = probation_label.lower()
    is_on_probation = "probation" in probation_text and all(
        token not in probation_text for token in ["no", "none", "not on", "clear"]
    )

    return {
        "student_id": student_id,
        "dept_sem": dept_sem,
        "student_name": student_name,
        "cumulative_gpa": cumulative_gpa,
        "semester_gpa": semester_gpa,
        "level_gpa": level_gpa,
        "level": level,
        "program": program,
        "department": department,
        "gender": gender,
        "birth_date": birth_date,
        "latest_semester": _extract_latest_semester(text),
        "academic_standing": academic_standing,
        "probation_label": probation_label,
        "is_on_probation": is_on_probation,
        "source_text_excerpt": text[:2000],
    }


def _json_safe_summary(parsed: dict) -> dict:
    summary = dict(parsed)
    for key in ("cumulative_gpa", "semester_gpa"):
        value = summary.get(key)
        if isinstance(value, Decimal):
            summary[key] = str(value)
    level_gpa = summary.get("level_gpa")
    if isinstance(level_gpa, Decimal):
        summary["level_gpa"] = str(level_gpa)
    return summary


def _normalize_short_label(value: str, default: str) -> str:
    cleaned = _clean(value)[:40]
    return cleaned or default


def _coerce_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        cooked: list[str] = []
        for item in value:
            if isinstance(item, dict):
                course = _clean(str(item.get("course") or ""))
                reason = _clean(str(item.get("reason") or ""))
                combined = " — ".join(part for part in [course, reason] if part)
                if combined:
                    cooked.append(combined)
                continue
            cleaned = _clean(str(item))
            if cleaned:
                cooked.append(cleaned)
        return cooked
    return [_clean(str(value))]


def _analysis_is_usable(data: dict) -> bool:
    if not isinstance(data, dict):
        return False
    if _clean(str(data.get("summary") or "")):
        return True
    for key in ("strengths", "weaknesses", "priority_courses", "actions"):
        value = data.get(key)
        if isinstance(value, list) and value:
            return True
    return False


def _default_analysis(parsed: dict, reason: str, model: str = "") -> dict:
    cgpa = parsed.get("cumulative_gpa")
    probation = bool(parsed.get("is_on_probation"))
    trend = "Stable"
    if cgpa is not None:
        try:
            cgpa_value = float(cgpa)
        except (TypeError, ValueError):
            cgpa_value = None
        if cgpa_value is not None and cgpa_value < 2.0:
            trend = "At Risk"
    if probation:
        trend = "Probation"
    return {
        "analysis_status": reason,
        "analysis_model": model,
        "summary": "AI advising analysis is not available yet for this profile.",
        "trend_label": trend,
        "attention_label": "Review",
        "strength_label": "Unknown",
        "focus_label": "Transcript Review",
        "strengths": [],
        "weaknesses": [],
        "priority_courses": [],
        "actions": [],
    }


def build_advising_ai_payload(*, parsed: dict, transcript_text: str, profile_id: int = 0) -> dict:
    """Test/helper: de-identified excerpt payload (production uses ``ai_privacy`` via ``ai_services``)."""
    from .ai_privacy import build_identifier_context, sanitize_transcript_text_for_ai

    ctx = build_identifier_context(
        profile_id=profile_id or 0,
        student_id=str(parsed.get("student_id") or ""),
        student_name=str(parsed.get("student_name") or ""),
        birth_date=str(parsed.get("birth_date") or ""),
        gender=str(parsed.get("gender") or ""),
        parsed_summary=parsed,
    )
    excerpt = sanitize_transcript_text_for_ai(transcript_text, ctx=ctx)
    return {
        "student_ref": ctx.student_ref,
        "level": parsed.get("level", ""),
        "latest_semester": parsed.get("latest_semester", ""),
        "cumulative_gpa": str(parsed.get("cumulative_gpa") or ""),
        "semester_gpa": str(parsed.get("semester_gpa") or ""),
        "probation_label": parsed.get("probation_label", ""),
        "academic_standing": parsed.get("academic_standing", ""),
        "program": parsed.get("program", ""),
        "department": parsed.get("department", ""),
        "transcript_evidence": excerpt,
    }


def analyze_student_profile(
    profile: AdvisingStudentProfile,
    *,
    job=None,
) -> AdvisingStudentProfile:
    from .ai_jobs import finalize_advising_ai_job_for_profile, mark_advising_ai_job_failed_exception

    if not profile.latest_transcript_artifact_id or not profile.latest_transcript_artifact or not profile.latest_transcript_artifact.file:
        profile.analysis_status = "ERROR"
        profile.analysis_json = _default_analysis(profile.transcript_summary_json or {}, "ERROR", "")
        profile.analysis_ran_at = timezone.now()
        profile.analysis_model = ""
        profile.save(update_fields=["analysis_status", "analysis_json", "analysis_ran_at", "analysis_model", "updated_at"])
        if job is not None:
            mark_advising_ai_job_failed_exception(
                job,
                RuntimeError("missing_transcript"),
                code="MISSING_TRANSCRIPT",
                user_message="AI advising analysis could not be completed because no transcript file is available.",
            )
        return profile

    transcript_file = profile.latest_transcript_artifact.file
    transcript_file.open("rb")
    try:
        transcript_bytes = transcript_file.read()
    finally:
        transcript_file.close()

    transcript_text = _extract_pdf_text(transcript_bytes)
    parsed = parse_transcript_text(transcript_text, fallback_name=profile.student_name or profile.student_id)
    parsed_summary = _json_safe_summary(parsed)
    profile.student_name = parsed.get("student_name", "") or profile.student_name
    profile.department = parsed.get("department", "")
    profile.specialization = parsed.get("program", "")
    profile.academic_level = parsed.get("level", "")
    profile.current_semester_label = parsed.get("latest_semester", "")
    profile.cumulative_gpa = parsed.get("cumulative_gpa")
    profile.semester_gpa = parsed.get("semester_gpa")
    profile.level_gpa = parsed.get("level_gpa")
    profile.level = parsed.get("level", "")
    profile.program = parsed.get("program", "")
    profile.academic_standing = parsed.get("academic_standing", "")
    profile.probation_status = parsed.get("probation_label", "")
    profile.probation_label = parsed.get("probation_label", "")
    profile.is_on_probation = bool(parsed.get("is_on_probation"))
    profile.transcript_summary_json = parsed_summary
    profile.source_freshness_json = {
        **(profile.source_freshness_json or {}),
        "transcript_refreshed_at": timezone.now().isoformat(),
    }
    apply_intake_classification_to_profile(profile, dept_sem_raw=parsed.get("dept_sem") or None)
    profile.save(
        update_fields=[
            "student_name",
            "department",
            "specialization",
            "academic_level",
            "current_semester_label",
            "cumulative_gpa",
            "semester_gpa",
            "level_gpa",
            "level",
            "program",
            "academic_standing",
            "probation_status",
            "probation_label",
            "is_on_probation",
            "intake_semester",
            "dept_entry_term_label",
            "dept_entry_sem_number",
            "intake_regime",
            "intake_classification_basis",
            "transcript_summary_json",
            "source_freshness_json",
            "updated_at",
        ]
    )
    bundle_meta: dict = {}
    try:
        _outputs, bundle_meta = generate_student_ai_bundle_with_meta(
            student=profile,
            transcript_text=transcript_text,
            parsed_summary=parsed_summary,
            force=True,
        )
    except AdvisingAIAborted:
        if job is not None:
            from .ai_jobs import mark_advising_ai_job_failed_cancelled

            mark_advising_ai_job_failed_cancelled(job)
        if AdvisingStudentProfile.objects.filter(pk=profile.pk).exists():
            profile = AdvisingStudentProfile.objects.get(pk=profile.pk)
            profile.analysis_status = "ERROR"
            profile.analysis_json = {
                **(profile.analysis_json or {}),
                "summary": "Analysis was cancelled or the advisee profile was removed.",
            }
            profile.analysis_ran_at = timezone.now()
            profile.save(update_fields=["analysis_status", "analysis_json", "analysis_ran_at", "updated_at"])
        return profile
    if job is not None:
        finalize_advising_ai_job_for_profile(job, profile, bundle_meta=bundle_meta)
    return profile


def enqueue_profile_analysis_tasks(profile_ids: list[int], requested_by=None) -> None:
    """After import, either Celery-queue analysis (fast HTTP) or run it in-process (ADVISING_ANALYSIS_SYNCHRONOUS_ON_IMPORT=1)."""
    ids = [int(pid) for pid in profile_ids if pid]
    if not ids:
        return

    def _enqueue():
        from .ai_cancel import clear_profile_ai_cancelled, revoke_advising_profile_celery_task
        from .ai_jobs import create_advising_ai_job
        from .models import AdvisingStudentProfile
        from .tasks import analyze_advising_profile_task

        use_sync = getattr(settings, "ADVISING_ANALYSIS_SYNCHRONOUS_ON_IMPORT", False)
        for profile_id in ids:
            clear_profile_ai_cancelled(profile_id)
            profile = AdvisingStudentProfile.objects.filter(pk=profile_id).first()
            if not profile:
                continue
            # Mark visible state immediately so the UI starts polling/animating even if the worker
            # starts later (or the user refreshes immediately after import).
            AdvisingStudentProfile.objects.filter(pk=profile_id).update(
                analysis_status="QUEUED",
                analysis_json={
                    "summary": "AI advising analysis is queued.",
                    "insight_summary": "AI advising analysis is queued.",
                },
                analysis_ran_at=None,
            )
            prev_tid = (
                AdvisingStudentProfile.objects.filter(pk=profile_id)
                .values_list("analysis_celery_task_id", flat=True)
                .first()
            )
            revoke_advising_profile_celery_task((prev_tid or "").strip() or None)
            job = create_advising_ai_job(profile, requested_by=requested_by)
            if use_sync:
                analyze_advising_profile_task.apply(args=[profile_id, job.pk])
            else:
                async_result = analyze_advising_profile_task.delay(profile_id, job.pk)
                job.celery_task_id = (async_result.id or "")[:255]
                job.save(update_fields=["celery_task_id", "updated_at"])
                AdvisingStudentProfile.objects.filter(pk=profile_id).update(analysis_celery_task_id=async_result.id)

    transaction.on_commit(_enqueue)


@transaction.atomic
def import_transcript_zip(*, uploaded_file, user) -> AdvisingImportBatch:
    zip_bytes = uploaded_file.read()
    zip_original = _safe_client_basename(getattr(uploaded_file, "name", "") or "transcripts.zip")
    if not zip_original.lower().endswith(".zip"):
        zip_original = (zip_original[:251] + ".zip")[:255] if zip_original else "transcripts.zip"
    zip_stored_name = _safe_storage_filename(zip_original, default="transcripts.zip", max_len=120)
    zip_artifact = Artifact.objects.create(
        artifact_type="ADVISING_TRANSCRIPT_ZIP",
        uploaded_by=user,
        file=ContentFile(zip_bytes, name=zip_stored_name),
        original_name=zip_original or "transcripts.zip",
        metadata={},
    )

    batch = AdvisingImportBatch.objects.create(
        uploaded_zip_artifact=zip_artifact,
        created_by=user,
        status="IMPORTED",
        summary_json={},
    )

    imported = 0
    updated = 0
    skipped: list[str] = []
    warnings: list[str] = []
    queued_profile_ids: list[int] = []
    seen_student_ids: set[str] = set()
    student_ids_transcript_merged_this_batch: set[str] = set()
    pdf_count = 0
    dept_sem_lookup_count = 0
    unchanged_duplicate_count = 0
    rejected_semester_count = 0
    rejected_not_on_advisee_roster_count = 0
    has_my_advisee_report = False
    advisee_roster_student_ids: set[str] = set()
    timetable_pdf_count = 0
    timetable_profiles_updated = 0
    timetable_skipped: list[str] = []
    timetable_warnings: list[str] = []

    try:
        with zipfile.ZipFile(BytesIO(zip_bytes)) as zf:
            all_names = [name for name in zf.namelist() if not name.endswith("/")]
            pdf_names = [name for name in all_names if Path(name).suffix.lower() == ".pdf"]
            roster_like_names = [
                name
                for name in all_names
                if Path(name).suffix.lower() in (".xls", ".htm", ".html", ".xlsx")
            ]
            pdf_count = len(pdf_names)
            if not pdf_names:
                raise ValueError("The ZIP does not contain any PDF files.")

            dept_sem_by_student: dict[str, str] = {}
            advisee_metrics_by_student: dict[str, dict] = {}

            for roster_path in roster_like_names:
                try:
                    raw = zf.read(roster_path)
                    text = _decode_zip_text(raw)
                except Exception:
                    warnings.append(f"{roster_path}: could not read roster file for Dept Sem mapping")
                    continue
                if _looks_like_advisee_roster(text):
                    has_my_advisee_report = True
                    advisee_roster_student_ids |= _extract_advisee_roster_student_ids(text)
                    _merge_dept_sem_map(dept_sem_by_student, text)
                    _merge_my_advisee_metrics_map(advisee_metrics_by_student, text)

            transcript_pdfs: list[tuple[str, bytes, str]] = []
            timetable_pdfs: list[tuple[str, bytes, str]] = []
            for pdf_name in pdf_names:
                pdf_bytes = zf.read(pdf_name)
                try:
                    text = _extract_pdf_text(pdf_bytes)
                except Exception:
                    skipped.append(f"{pdf_name}: could not read PDF text")
                    continue
                if _looks_like_advisee_roster(text):
                    has_my_advisee_report = True
                    advisee_roster_student_ids |= _extract_advisee_roster_student_ids(text)
                    _merge_dept_sem_map(dept_sem_by_student, text)
                    _merge_my_advisee_metrics_map(advisee_metrics_by_student, text)
                    skipped.append(
                        f"{pdf_name}: My Advisee roster export (Dept Sem mapping only; not imported as a transcript)"
                    )
                    continue
                if looks_like_timetable_pdf(
                    text=text, filename=pdf_name, roster_checker=_looks_like_advisee_roster
                ):
                    timetable_pdfs.append((pdf_name, pdf_bytes, text))
                    continue
                transcript_pdfs.append((pdf_name, pdf_bytes, text))

            require_my_advisee = getattr(settings, "ADVISING_IMPORT_REQUIRE_MY_ADVISEE_ROSTER", True)
            timetable_pdf_count = len(timetable_pdfs)
            seen_timetable_students: set[str] = set()

            def _timetable_student_allowed(sid: str) -> bool:
                if require_my_advisee and has_my_advisee_report:
                    return sid in advisee_roster_student_ids
                return True

            if require_my_advisee and transcript_pdfs:
                if not has_my_advisee_report:
                    raise ValueError(
                        "This ZIP must include your My Advisee report exported as PDF from the portal "
                        "so transcripts can be matched to your official advisee list. "
                        "Add that file to the folder and upload again."
                    )
                if not advisee_roster_student_ids:
                    raise ValueError(
                        "A My Advisee–style file was found, but no valid student numbers could be read from it. "
                        "Use the portal PDF export and ensure the report lists your advisees."
                    )

            for pdf_name, pdf_bytes, text in transcript_pdfs:
                parsed = parse_transcript_text(text, fallback_name=Path(pdf_name).stem)
                sid_raw = (parsed.get("student_id") or "").strip().upper()
                if not is_valid_utas_student_id(sid_raw):
                    fn_id = _extract_student_id_from_filename(pdf_name)
                    if fn_id:
                        sid_raw = fn_id
                if not sid_raw or not is_valid_utas_student_id(sid_raw):
                    skipped.append(f"{pdf_name}: no valid UTAS student number found")
                    continue
                student_id = sid_raw
                if parsed.get("student_id") != student_id:
                    parsed = {**parsed, "student_id": student_id}

                if (
                    require_my_advisee
                    and transcript_pdfs
                    and student_id not in advisee_roster_student_ids
                ):
                    rejected_not_on_advisee_roster_count += 1
                    skipped.append(
                        f"{pdf_name}: student {student_id} is not listed in the My Advisee report for this upload; "
                        "transcript was not imported (only advisees on your report can be imported)."
                    )
                    continue

                if student_id in seen_student_ids:
                    warnings.append(f"{pdf_name}: duplicate transcript for {student_id} in the same ZIP was skipped")
                    continue
                seen_student_ids.add(student_id)

                pdf_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
                existing_profile = (
                    AdvisingStudentProfile.objects.filter(advisor=user, student_id=student_id)
                    .select_related("latest_transcript_artifact")
                    .first()
                )
                if existing_profile and existing_profile.latest_transcript_artifact_id:
                    art = existing_profile.latest_transcript_artifact
                    stored_hash = (art.sha256 or "").strip()
                    if not stored_hash and art.file:
                        try:
                            art.file.open("rb")
                            try:
                                stored_hash = hashlib.sha256(art.file.read()).hexdigest()
                            finally:
                                art.file.close()
                        except Exception:
                            stored_hash = ""
                    if stored_hash and stored_hash == pdf_sha256:
                        unchanged_duplicate_count += 1
                        skipped.append(
                            f"{pdf_name}: transcript file is unchanged from the copy already stored for this advisee; "
                            "the profile card was not updated and AI analysis was not run."
                        )
                        continue

                ok_sem, sem_err = validate_transcript_semester_freshness(parsed.get("latest_semester") or "")
                if not ok_sem:
                    rejected_semester_count += 1
                    skipped.append(f"{pdf_name}: {sem_err}")
                    continue

                parsed_summary = _json_safe_summary(parsed)
                pdf_original = _safe_client_basename(Path(pdf_name).name)
                pdf_stored_name = _safe_storage_filename(f"{student_id}.pdf", default="transcript.pdf", max_len=120)
                transcript_artifact = Artifact.objects.create(
                    artifact_type="ADVISING_TRANSCRIPT_PDF",
                    uploaded_by=user,
                    file=ContentFile(pdf_bytes, name=pdf_stored_name),
                    original_name=pdf_original or f"{student_id}.pdf",
                    metadata={
                        "student_id": student_id,
                        "advising_import_batch_id": batch.id,
                        "source_path_in_zip": _truncate_chars(pdf_name.replace("\\", "/"), 512),
                    },
                )

                am = advisee_metrics_by_student.get(student_id, {})

                _existing_fresh = (
                    AdvisingStudentProfile.objects.filter(advisor=user, student_id=student_id).values_list(
                        "source_freshness_json", flat=True
                    ).first()
                    or {}
                )
                _now_iso = timezone.now().isoformat()
                _merged_fresh = {
                    **_existing_fresh,
                    "transcript_imported_at": _now_iso,
                    "latest_successful_import_batch_id": batch.id,
                }
                if student_id in dept_sem_by_student or student_id in advisee_metrics_by_student:
                    _merged_fresh["advisee_report_refreshed_at"] = _now_iso
                if am.get("gender_advisee"):
                    _merged_fresh["advisee_gender"] = am["gender_advisee"]
                if am.get("contact_type"):
                    _merged_fresh["advisee_contact_type"] = am["contact_type"]
                if (
                    am.get("advisee_gpa_sem") is not None
                    or am.get("advisee_gpa_acu") is not None
                    or am.get("advisee_gpa_lvl") is not None
                ):
                    _merged_fresh["advisee_report_gpas"] = {
                        "sem": str(am["advisee_gpa_sem"]) if am.get("advisee_gpa_sem") is not None else "",
                        "acu": str(am["advisee_gpa_acu"]) if am.get("advisee_gpa_acu") is not None else "",
                        "lvl": str(am["advisee_gpa_lvl"]) if am.get("advisee_gpa_lvl") is not None else "",
                    }

                transcript_level = _truncate_chars(parsed.get("level", ""), 128)
                academic_level_val = _truncate_chars(parsed.get("level", ""), 128)
                if am.get("academic_level_hint") and not transcript_level:
                    academic_level_val = _truncate_chars(am["academic_level_hint"], 128)

                profile_defaults: dict = {
                    "advisor": user,
                    "student_name": _truncate_chars(parsed.get("student_name", ""), 255),
                    "department": _truncate_chars(parsed.get("department", ""), 128),
                    "specialization": _truncate_chars(parsed.get("program", ""), 255),
                    "academic_level": academic_level_val,
                    "current_semester_label": _truncate_chars(parsed.get("latest_semester", ""), 64),
                    "cumulative_gpa": parsed.get("cumulative_gpa"),
                    "semester_gpa": parsed.get("semester_gpa"),
                    "level_gpa": parsed.get("level_gpa"),
                    "level": academic_level_val,
                    "program": _truncate_chars(parsed.get("program", ""), 255),
                    "academic_standing": _truncate_chars(parsed.get("academic_standing", ""), 128),
                    "probation_status": _truncate_chars(parsed.get("probation_label", ""), 128),
                    "probation_label": _truncate_chars(parsed.get("probation_label", ""), 128),
                    "is_on_probation": bool(parsed.get("is_on_probation")),
                    "source_freshness_json": _merged_fresh,
                    "analysis_status": "QUEUED",
                    "analysis_json": {
                        "summary": "AI advising analysis is queued.",
                        "insight_summary": "AI advising analysis is queued.",
                    },
                    "analysis_ran_at": None,
                    "analysis_model": "",
                    "transcript_summary_json": parsed_summary,
                    "latest_transcript_artifact": transcript_artifact,
                    "latest_import_batch": batch,
                }
                if am.get("fdl4_score") is not None:
                    profile_defaults["fdl4_score"] = am["fdl4_score"]
                if am.get("ielts_score") is not None:
                    profile_defaults["ielts_score"] = am["ielts_score"]
                if am.get("total_advised_current_sem") is not None:
                    profile_defaults["total_advised_current_sem"] = am["total_advised_current_sem"]
                if am.get("total_registered_current_sem") is not None:
                    profile_defaults["total_registered_current_sem"] = am["total_registered_current_sem"]
                if am.get("utas_email"):
                    profile_defaults["utas_email"] = am["utas_email"]
                if am.get("mobile_number"):
                    profile_defaults["mobile_number"] = _truncate_chars(am["mobile_number"], 64)
                if am.get("status_code"):
                    profile_defaults["status_code"] = _truncate_chars(am["status_code"], 64)

                obj, created = AdvisingStudentProfile.objects.update_or_create(
                    advisor=user,
                    student_id=student_id,
                    defaults=profile_defaults,
                )
                if created:
                    imported += 1
                else:
                    updated += 1
                raw_dept = _raw_dept_sem_for_intake(
                    student_id,
                    (parsed.get("dept_sem") or "").strip(),
                    dept_sem_by_student,
                    am,
                )
                if raw_dept:
                    intake_warning = apply_intake_classification_to_profile(obj, dept_sem_raw=raw_dept)
                else:
                    intake_warning = apply_intake_classification_to_profile(obj)
                if intake_warning:
                    warnings.append(f"{pdf_name}: {intake_warning}")
                if (
                    obj.intake_classification_basis == "DEPT_SEM_THRESHOLD"
                    and obj.intake_regime in {"OLD", "NEW"}
                    and not (obj.source_freshness_json or {}).get("advisee_report_refreshed_at")
                ):
                    _f = dict(obj.source_freshness_json or {})
                    _f["advisee_report_refreshed_at"] = timezone.now().isoformat()
                    obj.source_freshness_json = _f
                obj.save(
                    update_fields=[
                        "intake_semester",
                        "dept_entry_term_label",
                        "dept_entry_sem_number",
                        "intake_regime",
                        "intake_classification_basis",
                        "source_freshness_json",
                        "updated_at",
                    ]
                )
                student_ids_transcript_merged_this_batch.add(student_id)
                queued_profile_ids.append(obj.id)

            # Re-apply Dept Sem / intake (and advisee-only fields) from the My Advisee export for every
            # rostered advisee who already has a profile — including when the transcript PDF was skipped
            # as an unchanged duplicate, so Old/New badges stay aligned with the report on every upload.
            if has_my_advisee_report and advisee_roster_student_ids:
                _roster_refresh_iso = timezone.now().isoformat()
                for sid in sorted(advisee_roster_student_ids):
                    if sid in student_ids_transcript_merged_this_batch:
                        continue
                    profile = AdvisingStudentProfile.objects.filter(advisor=user, student_id=sid).first()
                    if not profile:
                        continue
                    am = advisee_metrics_by_student.get(sid, {})
                    raw_dept = _raw_dept_sem_for_intake(sid, "", dept_sem_by_student, am)
                    fresh = dict(profile.source_freshness_json or {})
                    if sid in dept_sem_by_student or sid in advisee_metrics_by_student:
                        fresh["advisee_report_refreshed_at"] = _roster_refresh_iso
                    if am.get("gender_advisee"):
                        fresh["advisee_gender"] = am["gender_advisee"]
                    if am.get("contact_type"):
                        fresh["advisee_contact_type"] = am["contact_type"]
                    if (
                        am.get("advisee_gpa_sem") is not None
                        or am.get("advisee_gpa_acu") is not None
                        or am.get("advisee_gpa_lvl") is not None
                    ):
                        fresh["advisee_report_gpas"] = {
                            "sem": str(am["advisee_gpa_sem"]) if am.get("advisee_gpa_sem") is not None else "",
                            "acu": str(am["advisee_gpa_acu"]) if am.get("advisee_gpa_acu") is not None else "",
                            "lvl": str(am["advisee_gpa_lvl"]) if am.get("advisee_gpa_lvl") is not None else "",
                        }
                    profile.source_freshness_json = fresh
                    if am.get("fdl4_score") is not None:
                        profile.fdl4_score = am["fdl4_score"]
                    if am.get("ielts_score") is not None:
                        profile.ielts_score = am["ielts_score"]
                    if am.get("total_advised_current_sem") is not None:
                        profile.total_advised_current_sem = am["total_advised_current_sem"]
                    if am.get("total_registered_current_sem") is not None:
                        profile.total_registered_current_sem = am["total_registered_current_sem"]
                    if am.get("utas_email"):
                        profile.utas_email = am["utas_email"]
                    if am.get("mobile_number"):
                        profile.mobile_number = _truncate_chars(am["mobile_number"], 64)
                    if am.get("status_code"):
                        profile.status_code = _truncate_chars(am["status_code"], 64)
                    if raw_dept:
                        roster_intake_warning = apply_intake_classification_to_profile(
                            profile, dept_sem_raw=raw_dept
                        )
                    else:
                        roster_intake_warning = apply_intake_classification_to_profile(profile)
                    if roster_intake_warning:
                        warnings.append(f"My Advisee roster ({sid}): {roster_intake_warning}")
                    if (
                        profile.intake_classification_basis == "DEPT_SEM_THRESHOLD"
                        and profile.intake_regime in {"OLD", "NEW"}
                        and not (profile.source_freshness_json or {}).get("advisee_report_refreshed_at")
                    ):
                        _f = dict(profile.source_freshness_json or {})
                        _f["advisee_report_refreshed_at"] = timezone.now().isoformat()
                        profile.source_freshness_json = _f
                    profile.save(
                        update_fields=[
                            "fdl4_score",
                            "ielts_score",
                            "total_advised_current_sem",
                            "total_registered_current_sem",
                            "utas_email",
                            "mobile_number",
                            "status_code",
                            "source_freshness_json",
                            "intake_semester",
                            "dept_entry_term_label",
                            "dept_entry_sem_number",
                            "intake_regime",
                            "intake_classification_basis",
                            "updated_at",
                        ]
                    )

            for pdf_name, pdf_bytes_tt, text in timetable_pdfs:
                try:
                    try:
                        parsed_tt = parse_timetable_pdf_bytes(pdf_bytes_tt, pdf_name)
                    except Exception as exc_bytes:
                        parsed_tt = parse_timetable_pdf_text(text, pdf_name)
                        timetable_warnings.append(
                            f"{pdf_name}: PDF table parse failed ({exc_bytes}); used plain-text fallback."
                        )
                except Exception as exc:
                    timetable_skipped.append(f"{pdf_name}: timetable parse error ({exc})")
                    continue
                sid = (parsed_tt.student_id or "").strip().upper()
                if not sid or not is_valid_utas_student_id(sid):
                    timetable_skipped.append(f"{pdf_name}: no valid student number in timetable")
                    continue
                if not _timetable_student_allowed(sid):
                    timetable_skipped.append(
                        f"{pdf_name}: student {sid} not on My Advisee roster; timetable not applied"
                    )
                    continue
                if sid in seen_timetable_students:
                    timetable_warnings.append(f"{pdf_name}: duplicate timetable for {sid} in this ZIP; skipped")
                    continue
                profile = AdvisingStudentProfile.objects.filter(advisor=user, student_id=sid).first()
                if not profile:
                    timetable_skipped.append(
                        f"{pdf_name}: no advisee profile for {sid}; import a transcript for this student first"
                    )
                    continue
                if not parsed_tt.courses:
                    timetable_skipped.append(f"{pdf_name}: timetable contained no course rows")
                    for w in parsed_tt.parse_warnings or []:
                        timetable_warnings.append(f"{pdf_name}: {w}")
                    continue
                seen_timetable_students.add(sid)
                timetable_courses = collapse_registration_courses(parsed_tt.courses)
                try:
                    StudentCurrentRegistration.objects.filter(profile=profile).delete()
                    StudentCurrentRegistration.objects.bulk_create(
                        [
                            StudentCurrentRegistration(
                                profile=profile,
                                course_code=_truncate_chars(c.code, 32),
                                course_title=_truncate_chars(c.title, 255),
                                section=_truncate_chars(c.section, 32),
                                session_slots=max(1, int(c.session_slots or 1)),
                                term_label=_truncate_chars(parsed_tt.term_label, 64),
                                source_path_in_zip=_truncate_chars(pdf_name.replace("\\", "/"), 512),
                                import_batch=batch,
                            )
                            for c in timetable_courses
                        ]
                    )
                except Exception as exc:
                    timetable_skipped.append(f"{pdf_name}: could not save timetable rows ({exc})")
                    continue
                fresh = dict(profile.source_freshness_json or {})
                fresh["timetable_imported_at"] = timezone.now().isoformat()
                if parsed_tt.term_label:
                    fresh["timetable_term_label"] = _truncate_chars(parsed_tt.term_label, 64)
                fresh["timetable_course_count"] = len(timetable_courses)
                fresh["timetable_source_in_zip"] = _truncate_chars(pdf_name.replace("\\", "/"), 512)
                profile.source_freshness_json = fresh
                profile.save(update_fields=["source_freshness_json", "updated_at"])
                timetable_profiles_updated += 1
                for w in parsed_tt.parse_warnings or []:
                    timetable_warnings.append(f"{pdf_name}: {w}")

            dept_sem_lookup_count = len(dept_sem_by_student)
    except zipfile.BadZipFile as exc:
        raise ValueError("The uploaded file is not a valid ZIP archive.") from exc

    if queued_profile_ids:
        enqueue_profile_analysis_tasks(queued_profile_ids, requested_by=user)

    batch.summary_json = {
        "pdf_count": pdf_count,
        "imported": imported,
        "updated": updated,
        "skipped": skipped,
        "warnings": warnings,
        "warning_count": len(warnings),
        "skipped_count": len(skipped),
        "queued_profile_count": len(queued_profile_ids),
        "dept_sem_lookup_count": dept_sem_lookup_count,
        "unchanged_duplicate_count": unchanged_duplicate_count,
        "rejected_semester_count": rejected_semester_count,
        "rejected_not_on_advisee_roster_count": rejected_not_on_advisee_roster_count,
        "my_advisee_roster_student_count": len(advisee_roster_student_ids) if has_my_advisee_report else 0,
        "timetable": {
            "pdf_files_seen": timetable_pdf_count,
            "profiles_updated": timetable_profiles_updated,
            "skipped": timetable_skipped,
            "warnings": timetable_warnings,
            "timetable_warning_count": len(timetable_warnings),
            "timetable_skipped_count": len(timetable_skipped),
        },
        "generated_at": timezone.now().isoformat(),
    }
    if imported == 0 and updated == 0:
        # Transcript PDFs may all be unchanged duplicates, or timetable-only refresh may apply.
        batch.status = (
            "IMPORTED" if (unchanged_duplicate_count > 0 or timetable_profiles_updated > 0) else "FAILED"
        )
    batch.save(update_fields=["summary_json", "status", "updated_at"])
    return batch
