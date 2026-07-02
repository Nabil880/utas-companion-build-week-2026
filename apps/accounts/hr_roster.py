"""Parse Engineering HR roster spreadsheet for staff identity reconciliation (CR-2A)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

from apps.accounts.staff_org import CANONICAL_ENGINEERING_DEPT, resolve_unit_for_org_chart
from apps.accounts.utas_branches import UtasBranch

try:
    import openpyxl
except ImportError:  # pragma: no cover - guarded at runtime
    openpyxl = None

DEFAULT_HR_ROSTER_FILENAME = (
    "UPDATED- list-Engineering staff directory for unit management evaluation_2025-26.xlsx"
)

UNIT_MARKER_TO_CANONICAL = {
    "CAE": "Civil & Architectural Engineering",
    "EECE": "Electrical, Electronics & Computer Engineering",
    "MCE": "Mechanical & Chemical Engineering",
}

MARKER_HOD = "HOD"
MARKER_HOU = "HOU"
UNIT_MARKERS = set(UNIT_MARKER_TO_CANONICAL)


@dataclass
class HRRosterEntry:
    full_name: str
    email: str
    branch: str
    department: str
    unit: str
    unit_code: str
    marker: str
    is_hod: bool
    is_hou: bool
    row_number: int
    serial_number: str = ""


@dataclass
class HRRosterParseResult:
    entries: list[HRRosterEntry] = field(default_factory=list)
    rows_without_valid_email: list[dict] = field(default_factory=list)
    sheet_name: str = ""


def get_hr_roster_path(custom_path: str | Path | None = None) -> Path:
    if custom_path:
        return Path(custom_path)
    configured = getattr(settings, "HR_ROSTER_PATH", "") or ""
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        return path
    return Path(settings.BASE_DIR) / DEFAULT_HR_ROSTER_FILENAME


def clean_person_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", str(name or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_person_name(name: str) -> str:
    text = clean_person_name(name).casefold()
    for prefix in ("dr.", "dr", "mr.", "mr", "ms.", "ms", "mrs.", "mrs", "prof.", "prof", "eng.", "eng"):
        if text.startswith(prefix + " "):
            text = text[len(prefix) + 1 :].strip()
            break
    return text


def clean_email(raw) -> str:
    text = unicodedata.normalize("NFKC", str(raw or ""))
    for ch in ("\u00a0", "\u200b", "\u200c", "\u200d", "\ufeff"):
        text = text.replace(ch, "")
    text = text.strip().lower()
    while text.endswith(".") and "@" in text:
        text = text[:-1]
    return text


def is_valid_email(email: str) -> bool:
    return bool(email) and "@" in email and "." in email.split("@", 1)[-1]


def _normalize_marker(raw) -> str:
    text = unicodedata.normalize("NFKC", str(raw or "")).strip().upper()
    text = re.sub(r"\s+", " ", text)
    if text in {"HEAD OF DEPARTMENT", "HEAD OF DEPT"}:
        return MARKER_HOD
    if text in {"HEAD OF UNIT", "HEAD OF UNITS"}:
        return MARKER_HOU
    return text


def _cell_str(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _find_header_row(rows: list[tuple]) -> tuple[int, dict[str, int]] | None:
    for idx, row in enumerate(rows):
        lowered = [_cell_str(cell).casefold() for cell in row]
        if "full name" in lowered and any("email" in cell for cell in lowered):
            columns: dict[str, int] = {}
            for col_idx, label in enumerate(lowered):
                if label in {"role/unit", "role", "unit", "marker", "role / unit"}:
                    columns["marker"] = col_idx
                elif label in {"s/n", "sn", "s.no", "s no", "serial"}:
                    columns["serial"] = col_idx
                elif label in {"full name", "name"}:
                    columns["name"] = col_idx
                elif "email" in label:
                    columns["email"] = col_idx
            if "name" in columns and "email" in columns:
                if "marker" not in columns:
                    columns["marker"] = 0
                if "serial" not in columns:
                    columns["serial"] = 1 if columns["marker"] == 0 else 0
                return idx, columns
    return None


def parse_hr_roster_workbook(path: Path) -> HRRosterParseResult:
    if openpyxl is None:
        raise RuntimeError("openpyxl is required. Install with: pip install openpyxl")
    if not path.exists():
        raise FileNotFoundError(f"HR roster file not found: {path}")

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheet_name = "Department" if "Department" in wb.sheetnames else wb.sheetnames[0]
    ws = wb[sheet_name]
    raw_rows = [tuple(row) for row in ws.iter_rows(values_only=True)]
    wb.close()

    header = _find_header_row(raw_rows)
    if not header:
        raise ValueError(f"Could not locate header row with Full Name and email in sheet {sheet_name!r}")

    header_idx, columns = header
    result = HRRosterParseResult(sheet_name=sheet_name)
    current_unit_code = ""
    current_unit_name = ""

    for row_number, row in enumerate(raw_rows[header_idx + 1 :], start=header_idx + 2):
        marker_raw = _cell_str(row[columns["marker"]]) if columns["marker"] < len(row) else ""
        marker = _normalize_marker(marker_raw)
        if marker in UNIT_MARKERS:
            current_unit_code = marker
            current_unit_name = UNIT_MARKER_TO_CANONICAL[marker]
            if all(not _cell_str(row[idx]) for idx in columns.values() if idx < len(row) and idx != columns["marker"]):
                continue
        name = clean_person_name(row[columns["name"]] if columns["name"] < len(row) else "")
        email = clean_email(row[columns["email"]] if columns["email"] < len(row) else "")
        serial = _cell_str(row[columns["serial"]]) if columns["serial"] < len(row) else ""

        if not name and not email:
            continue
        if not is_valid_email(email):
            result.rows_without_valid_email.append(
                {
                    "row_number": row_number,
                    "full_name": name,
                    "email_raw": _cell_str(row[columns["email"]] if columns["email"] < len(row) else ""),
                    "marker": marker_raw or marker,
                    "reason": "Missing or invalid email",
                }
            )
            continue

        is_hod = marker == MARKER_HOD
        is_hou = marker == MARKER_HOU
        result.entries.append(
            HRRosterEntry(
                full_name=name,
                email=email,
                branch=UtasBranch.MUSCAT,
                department=CANONICAL_ENGINEERING_DEPT,
                unit=current_unit_name,
                unit_code=current_unit_code,
                marker=marker_raw or marker,
                is_hod=is_hod,
                is_hou=is_hou,
                row_number=row_number,
                serial_number=serial,
            )
        )
    return result


def resolve_profile_unit(unit: str) -> str:
    return resolve_unit_for_org_chart(unit or "")


def engineering_department_aliases() -> set[str]:
    return {
        CANONICAL_ENGINEERING_DEPT,
        "Department of Engineering & Technology",
        "Engineering and Technology",
    }
