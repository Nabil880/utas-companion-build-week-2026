from __future__ import annotations

import re
from dataclasses import dataclass

from apps.catalog.models import AcademicTermSequence


INTAKE_REGIME_OLD = "OLD"
INTAKE_REGIME_NEW = "NEW"
INTAKE_CLASSIFICATION_BASIS_DEPT_SEM_THRESHOLD = "DEPT_SEM_THRESHOLD"

TERM_TOKEN_MAP = {
    "FALL": "Fall",
    "SPRING": "Spring",
    "SUMMER": "Summer",
}


@dataclass(frozen=True)
class IntakeClassificationResult:
    raw_value: str
    normalized_term_label: str
    semester_number: int | None
    intake_regime: str
    basis: str
    warning: str


def normalize_dept_sem_label(raw_value: str) -> str:
    value = " ".join(str(raw_value or "").replace("-", " ").split()).strip()
    if not value:
        return ""

    upper = value.upper()
    year_first = re.fullmatch(r"(?P<year>20\d{2})\s+(?P<term>FALL|SPRING|SUMMER)", upper)
    if year_first:
        return f"{year_first.group('year')} {TERM_TOKEN_MAP[year_first.group('term')]}"

    term_first = re.fullmatch(r"(?P<term>FALL|SPRING|SUMMER)\s+(?P<year>20\d{2})", upper)
    if term_first:
        return f"{term_first.group('year')} {TERM_TOKEN_MAP[term_first.group('term')]}"

    return ""


def resolve_intake_classification(dept_sem_raw: str) -> IntakeClassificationResult:
    raw_value = str(dept_sem_raw or "").strip()
    normalized = normalize_dept_sem_label(raw_value)
    if not raw_value:
        return IntakeClassificationResult(
            raw_value="",
            normalized_term_label="",
            semester_number=None,
            intake_regime="",
            basis="",
            warning="",
        )
    if not normalized:
        return IntakeClassificationResult(
            raw_value=raw_value,
            normalized_term_label="",
            semester_number=None,
            intake_regime="",
            basis="",
            warning=f"Dept Sem '{raw_value}' could not be normalized to an academic term label.",
        )

    term = AcademicTermSequence.objects.filter(term_label=normalized).first()
    if not term:
        # Robust fallback: compute the intake regime directly from the normalized label.
        # This avoids "missing intake" when the catalog term sequence table isn't seeded for older terms.
        # Anchor: 2022 Fall is the first NEW intake term.
        ym = re.fullmatch(r"(?P<year>20\d{2})\s+(?P<term>Fall|Spring|Summer)", normalized)
        if ym:
            year = int(ym.group("year"))
            term_token = ym.group("term").upper()
            # Academic-year ordering that makes 2021 Summer immediately precede 2022 Fall.
            # Fall (0) -> Spring (1) -> Summer (2)
            term_rank = {"FALL": 0, "SPRING": 1, "SUMMER": 2}.get(term_token, 0)
            anchor_year = 2022
            anchor_rank = 0  # Fall
            anchor_semester_number = 59
            derived_sem_number = anchor_semester_number + ((year * 3 + term_rank) - (anchor_year * 3 + anchor_rank))
            regime = INTAKE_REGIME_OLD if (year, term_rank) < (anchor_year, anchor_rank) else INTAKE_REGIME_NEW
            return IntakeClassificationResult(
                raw_value=raw_value,
                normalized_term_label=normalized,
                semester_number=derived_sem_number,
                intake_regime=regime,
                basis=INTAKE_CLASSIFICATION_BASIS_DEPT_SEM_THRESHOLD,
                warning="",
            )
        return IntakeClassificationResult(
            raw_value=raw_value,
            normalized_term_label=normalized,
            semester_number=None,
            intake_regime="",
            basis="",
            warning=f"Dept Sem '{raw_value}' normalized to '{normalized}' but no AcademicTermSequence row exists for it.",
        )

    # Old intake: AcademicTermSequence.semester_number < 59 (e.g. 58 = 2021 Summer). New: >= 59 (2022 Fall onward).
    regime = INTAKE_REGIME_OLD if term.semester_number < 59 else INTAKE_REGIME_NEW
    return IntakeClassificationResult(
        raw_value=raw_value,
        normalized_term_label=normalized,
        semester_number=term.semester_number,
        intake_regime=regime,
        basis=INTAKE_CLASSIFICATION_BASIS_DEPT_SEM_THRESHOLD,
        warning="",
    )


def apply_intake_classification_to_profile(profile, *, dept_sem_raw: str | None = None) -> str:
    raw_value = dept_sem_raw if dept_sem_raw is not None else profile.intake_semester
    result = resolve_intake_classification(raw_value)
    freshness = dict(profile.source_freshness_json or {})

    if not raw_value:
        profile.dept_entry_term_label = ""
        profile.dept_entry_sem_number = None
        profile.intake_regime = ""
        profile.intake_classification_basis = ""
        freshness.pop("intake_classification_warning", None)
        profile.source_freshness_json = freshness
        return ""

    if result.warning:
        profile.dept_entry_term_label = result.normalized_term_label
        profile.dept_entry_sem_number = None
        profile.intake_regime = ""
        profile.intake_classification_basis = ""
        freshness["intake_classification_warning"] = result.warning
        profile.source_freshness_json = freshness
        return result.warning

    profile.intake_semester = result.raw_value
    profile.dept_entry_term_label = result.normalized_term_label
    profile.dept_entry_sem_number = result.semester_number
    profile.intake_regime = result.intake_regime
    profile.intake_classification_basis = result.basis
    freshness.pop("intake_classification_warning", None)
    profile.source_freshness_json = freshness
    return ""
