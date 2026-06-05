"""
Course-type-driven assessment scheme binding (corrective phase).

We bind a deterministic, offering-specific snapshot into
`FinalResultsOffering.assessment_scheme_json` so later phases can:
- generate marks-entry UI consistently
- validate which components are active
- know lab activity slot structure before any marks are entered

Uses ONLY the mapping tables provided in the spec.
"""

from __future__ import annotations

from typing import Any


SCHEME_VERSION = 3


# ==================================================
# A. OVERALL COURSE COMPONENT WEIGHTS BY COURSE TYPE
# ==================================================
# Format: Type N = Test 1, Mid, Test 2, Lab Total, Final Exam
OVERALL_WEIGHTS: dict[int, dict[str, int]] = {
    1: {"test1": 10, "mid": 20, "test2": 0, "lab_total": 30, "final_exam": 40},
    2: {"test1": 10, "mid": 0, "test2": 0, "lab_total": 70, "final_exam": 20},
    3: {"test1": 0, "mid": 0, "test2": 0, "lab_total": 100, "final_exam": 0},
    4: {"test1": 15, "mid": 20, "test2": 15, "lab_total": 0, "final_exam": 50},
    5: {"test1": 5, "mid": 0, "test2": 0, "lab_total": 75, "final_exam": 20},
    6: {"test1": 15, "mid": 20, "test2": 0, "lab_total": 25, "final_exam": 40},
    7: {"test1": 10, "mid": 0, "test2": 0, "lab_total": 50, "final_exam": 40},
    8: {"test1": 10, "mid": 0, "test2": 10, "lab_total": 80, "final_exam": 0},
    9: {"test1": 10, "mid": 0, "test2": 10, "lab_total": 60, "final_exam": 20},
}


# ===============================================
# B. LAB SUBSTRUCTURE WEIGHTS BY COURSE TYPE
# ===============================================
# Format: Type N = Lab Total = Activity + Mid Assessment + Final Assessment
LAB_SUBWEIGHTS: dict[int, dict[str, int]] = {
    1: {"lab_total": 30, "lab_activity": 20, "lab_mid_assessment": 0, "lab_final_assessment": 10},
    2: {"lab_total": 70, "lab_activity": 50, "lab_mid_assessment": 10, "lab_final_assessment": 10},
    3: {"lab_total": 100, "lab_activity": 80, "lab_mid_assessment": 10, "lab_final_assessment": 10},
    4: {"lab_total": 0, "lab_activity": 0, "lab_mid_assessment": 0, "lab_final_assessment": 0},
    5: {"lab_total": 75, "lab_activity": 55, "lab_mid_assessment": 10, "lab_final_assessment": 10},
    6: {"lab_total": 25, "lab_activity": 20, "lab_mid_assessment": 0, "lab_final_assessment": 5},
    7: {"lab_total": 50, "lab_activity": 50, "lab_mid_assessment": 0, "lab_final_assessment": 0},
    8: {"lab_total": 80, "lab_activity": 40, "lab_mid_assessment": 20, "lab_final_assessment": 20},
    9: {"lab_total": 60, "lab_activity": 20, "lab_mid_assessment": 20, "lab_final_assessment": 20},
}


def _sum_enabled_weights(items: dict[str, dict[str, Any]]) -> int:
    total = 0
    for v in (items or {}).values():
        if not isinstance(v, dict):
            continue
        if v.get("enabled") is True:
            total += int(v.get("weight") or 0)
    return total


def bind_scheme_for_course(*, course) -> dict[str, Any]:
    """
    Bind a scheme for a catalog.Course.

    Uses ONLY the provided mapping tables:
    - Overall component weights (Test1/Mid/Test2/LabTotal/FinalExam)
    - Lab substructure weights (Activity/MidAssessment/FinalAssessment)
    """
    type_no = getattr(course, "course_type", None)
    # Store a label for convenience/debug; this is derived from the integer field.
    type_label = f"Type {type_no}" if type_no else ""
    if not type_no or int(type_no) not in OVERALL_WEIGHTS or int(type_no) not in LAB_SUBWEIGHTS:
        # Deterministic fallback: keep roster import usable even when catalog data
        # isn't configured yet. Marks-entry UI/validation should later block on this.
        theory_items = {
            "test1": {"enabled": False, "weight": 0, "field": "test1_mark"},
            "mid": {"enabled": False, "weight": 0, "field": "mid_mark"},
            "test2": {"enabled": False, "weight": 0, "field": "test2_mark"},
            "final_exam": {"enabled": False, "weight": 0, "field": "final_exam_mark"},
        }
        lab_items = {
            "lab_total": {"enabled": False, "weight": 0},
            "lab_activity": {"enabled": False, "weight": 0, "activity_count": 0},
            "lab_mid_assessment": {"enabled": False, "weight": 0},
            "lab_final_assessment": {"enabled": False, "weight": 0},
        }
        return {
            "version": SCHEME_VERSION,
            "course_type": {"type_no": None, "label": type_label, "error": "UNBOUND_COURSE_TYPE"},
            "theory_enabled": True,
            "lab_enabled": False,
            "components": {
                "theory": {"enabled": True, "items": theory_items, "total_weight": 0},
                "lab": {"enabled": False, "items": lab_items, "lab_total_weight": 0, "lab_sub_total_weight": 0, "activity_count_default": 0},
            },
            "overall_total_weight": 0,
        }

    type_no = int(type_no)
    overall = OVERALL_WEIGHTS[type_no]
    labsub = LAB_SUBWEIGHTS[type_no]

    lab_total_weight = int(overall["lab_total"])
    lab_enabled = lab_total_weight > 0

    theory_items = {
        "test1": {"enabled": overall["test1"] > 0, "weight": int(overall["test1"]), "field": "test1_mark"},
        "mid": {"enabled": overall["mid"] > 0, "weight": int(overall["mid"]), "field": "mid_mark"},
        "test2": {"enabled": overall["test2"] > 0, "weight": int(overall["test2"]), "field": "test2_mark"},
        "final_exam": {
            "enabled": overall["final_exam"] > 0,
            "weight": int(overall["final_exam"]),
            "field": "final_exam_mark",
        },
    }

    # Temporary default until institution confirms exact experiment count per course.
    default_activity_count = 10

    lab_items = {
        "lab_total": {"enabled": lab_enabled, "weight": lab_total_weight},
        "lab_activity": {
            "enabled": lab_enabled and int(labsub["lab_activity"]) > 0,
            "weight": int(labsub["lab_activity"]),
            "activity_count": default_activity_count if int(labsub["lab_activity"]) > 0 else 0,
        },
        "lab_mid_assessment": {
            "enabled": lab_enabled and int(labsub["lab_mid_assessment"]) > 0,
            "weight": int(labsub["lab_mid_assessment"]),
        },
        "lab_final_assessment": {
            "enabled": lab_enabled and int(labsub["lab_final_assessment"]) > 0,
            "weight": int(labsub["lab_final_assessment"]),
        },
    }

    theory_total = _sum_enabled_weights(theory_items)
    lab_sub_total = _sum_enabled_weights({k: v for k, v in lab_items.items() if k != "lab_total"})
    overall_total = theory_total + lab_total_weight
    scheme = {
        "version": SCHEME_VERSION,
        "course_type": {"type_no": type_no, "label": type_label},
        "theory_enabled": True,
        "lab_enabled": lab_enabled,
        "components": {
            "theory": {"enabled": True, "items": theory_items, "total_weight": theory_total},
            "lab": {
                "enabled": lab_enabled,
                "items": lab_items,
                "lab_total_weight": lab_total_weight,
                "lab_sub_total_weight": lab_sub_total,
                "activity_count_default": lab_items["lab_activity"]["activity_count"],
            },
        },
        "overall_total_weight": overall_total,
    }
    return scheme

