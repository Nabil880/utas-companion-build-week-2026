"""Predefined Ejada action-plan templates for seed_ejada_role_templates."""

from __future__ import annotations

from decimal import Decimal

from apps.ejada.models import EjadaKeyResultTemplate as KRT
from apps.ejada.models import EjadaObjectiveTemplate as OT
from apps.ejada.role_mapping import (
    KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN,
    KEY_LECTURER,
    KEY_PC_CT_HEAD_COMMITTEE,
    KEY_SPECIALIST,
)


def _fixed_kr(
    code,
    title,
    weight,
    evidence_mode,
    reviewer_role_key="",
    sort_order=0,
):
    return {
        "code": code,
        "title": title,
        "weight": Decimal(str(weight)),
        "evidence_mode": evidence_mode,
        "reviewer_role_key": reviewer_role_key,
        "sort_order": sort_order,
        "active": True,
        "is_optional": False,
        "contributes_to_optional_pool": False,
    }


def _optional_kr(
    code,
    title,
    weight,
    evidence_mode,
    reviewer_role_key="",
    sort_order=0,
):
    return {
        "code": code,
        "title": title,
        "weight": Decimal(str(weight)),
        "evidence_mode": evidence_mode,
        "reviewer_role_key": reviewer_role_key,
        "sort_order": sort_order,
        "active": True,
        "is_optional": True,
        "contributes_to_optional_pool": True,
    }


def _fixed_obj(code, title, intended_weight, sort_order, key_results):
    weight = Decimal(str(intended_weight))
    return {
        "code": code,
        "title": title,
        "intended_weight": weight,
        "selection_mode": OT.SELECTION_FIXED,
        "required_selected_weight": weight,
        "sort_order": sort_order,
        "active": True,
        "key_results": key_results,
    }


def _optional_pool_obj(code, title, intended_weight, required_selected_weight, sort_order, key_results):
    return {
        "code": code,
        "title": title,
        "intended_weight": Decimal(str(intended_weight)),
        "selection_mode": OT.SELECTION_OPTIONAL_POOL,
        "required_selected_weight": Decimal(str(required_selected_weight)),
        "sort_order": sort_order,
        "active": True,
        "key_results": key_results,
    }


SHARED_OPTIONAL_KR_POOL = [
    _optional_kr(
        "O3.1",
        "Submit proposal / publish / book chapter / patent",
        20,
        KRT.EVIDENCE_MANUAL,
        "HOU",
        1,
    ),
    _optional_kr(
        "O3.2",
        "Lead innovation or industry-linked projects",
        10,
        KRT.EVIDENCE_MANUAL,
        "HOU",
        2,
    ),
    _optional_kr(
        "O3.3",
        "Student projects in conferences, hackathons, competitions, publications, or patents",
        10,
        KRT.EVIDENCE_MANUAL,
        "HOU",
        3,
    ),
    _optional_kr(
        "O3.4",
        "Build industry and community partnerships / lab improvements",
        10,
        KRT.EVIDENCE_MANUAL,
        "HOU",
        4,
    ),
    _optional_kr(
        "O3.5",
        "Specialized training / enhance teaching skills",
        10,
        KRT.EVIDENCE_MANUAL,
        "HOU",
        5,
    ),
    _optional_kr(
        "O3.6",
        "Educational, outreach, or community service events",
        10,
        KRT.EVIDENCE_MANUAL,
        "HOU",
        6,
    ),
    _optional_kr(
        "O3.7",
        "Initiatives contributing to Unit's development",
        10,
        KRT.EVIDENCE_MANUAL,
        "HOU",
        7,
    ),
    _optional_kr(
        "O3.8",
        "Other works assigned by top management",
        10,
        KRT.EVIDENCE_REVIEWER,
        "HOU",
        8,
    ),
]


_LECTURER_OBJECTIVES = [
    _fixed_obj(
        "O1",
        "Provide quality teaching and learning",
        40,
        1,
        [
            _fixed_kr(
                "O1.1",
                "Course Delivery & QA Compliance",
                20,
                KRT.EVIDENCE_SYSTEM,
                "PROGRAM_COORDINATOR",
                1,
            ),
            _fixed_kr(
                "O1.2",
                "Content Enhancement & Quality / Implement innovative teaching techniques",
                15,
                KRT.EVIDENCE_MANUAL,
                "HOU",
                2,
            ),
            _fixed_kr("O1.3", "Invigilation Duties", 5, KRT.EVIDENCE_MANUAL, "HOU", 3),
        ],
    ),
    _fixed_obj(
        "O2",
        "Effective Advising and Admin work",
        30,
        2,
        [
            _fixed_kr(
                "O2.1",
                "Completion of sectional committee action plan activities",
                10,
                KRT.EVIDENCE_REVIEWER,
                "COMMITTEE_HEAD",
                1,
            ),
            _fixed_kr(
                "O2.2",
                "Advisory Records, Remedial Plans & CIMS Advising",
                20,
                KRT.EVIDENCE_SYSTEM,
                "REGISTRAR",
                2,
            ),
        ],
    ),
    _optional_pool_obj(
        "O3",
        "Initiatives contributing to Section's development",
        30,
        30,
        3,
        list(SHARED_OPTIONAL_KR_POOL),
    ),
]

_INSTRUCTOR_OBJECTIVES = [
    _fixed_obj(
        "O1",
        "Provide quality teaching and learning",
        30,
        1,
        [
            _fixed_kr(
                "O1.1",
                "Course Delivery & QA Compliance for practical courses",
                15,
                KRT.EVIDENCE_SYSTEM,
                "PROGRAM_COORDINATOR",
                1,
            ),
            _fixed_kr(
                "O1.2",
                "Content Enhancement & Quality / Innovative Practices in Practical Sessions",
                10,
                KRT.EVIDENCE_MANUAL,
                "HOU",
                2,
            ),
            _fixed_kr("O1.3", "Invigilation Duties", 5, KRT.EVIDENCE_MANUAL, "HOU", 3),
        ],
    ),
    _fixed_obj(
        "O2",
        "Effective Advising and Admin work",
        50,
        2,
        [
            _fixed_kr(
                "O2.1",
                "Completion of sectional committee action plan activities",
                10,
                KRT.EVIDENCE_REVIEWER,
                "COMMITTEE_HEAD",
                1,
            ),
            _fixed_kr(
                "O2.2",
                "Advisory Records, Remedial Plans & CIMS Advising",
                20,
                KRT.EVIDENCE_SYSTEM,
                "REGISTRAR",
                2,
            ),
            _fixed_kr(
                "O2.3",
                "Manage task assigned by Chief Technician",
                20,
                KRT.EVIDENCE_REVIEWER,
                "CHIEF_T",
                3,
            ),
        ],
    ),
    _optional_pool_obj(
        "O3",
        "Initiatives contributing to Section's development",
        20,
        20,
        3,
        list(SHARED_OPTIONAL_KR_POOL),
    ),
]

_PC_CT_OBJECTIVES = [
    _fixed_obj(
        "O1",
        "Provide quality teaching and learning",
        40,
        1,
        [
            _fixed_kr(
                "O1.1",
                "Course Delivery & QA Compliance",
                20,
                KRT.EVIDENCE_SYSTEM,
                "PROGRAM_COORDINATOR",
                1,
            ),
            _fixed_kr(
                "O1.2",
                "Content Enhancement & Quality / Implement innovative teaching techniques",
                15,
                KRT.EVIDENCE_MANUAL,
                "HOU",
                2,
            ),
            _fixed_kr("O1.3", "Invigilation Duties", 5, KRT.EVIDENCE_MANUAL, "HOU", 3),
        ],
    ),
    _fixed_obj(
        "O2",
        "Effective Advising and Admin work",
        40,
        2,
        [
            _fixed_kr(
                "O2.1",
                "Completion of unit/department action plans in accordance with MASAR deadlines",
                20,
                KRT.EVIDENCE_REVIEWER,
                "HOU",
                1,
            ),
            _fixed_kr(
                "O2.2",
                "Advisory Records, Remedial Plans & CIMS Advising",
                20,
                KRT.EVIDENCE_SYSTEM,
                "REGISTRAR",
                2,
            ),
        ],
    ),
    _optional_pool_obj(
        "O3",
        "Initiatives contributing to Section's development",
        20,
        20,
        3,
        list(SHARED_OPTIONAL_KR_POOL),
    ),
]

_SPECIALIST_OBJECTIVES = [
    _fixed_obj(
        "O1",
        "Provide assistance to teachers",
        30,
        1,
        [
            _fixed_kr(
                "O1.1",
                "Laboratory Setup for Practical Classes",
                25,
                KRT.EVIDENCE_MANUAL,
                "HOU",
                1,
            ),
            _fixed_kr("O1.2", "Invigilation Duties", 5, KRT.EVIDENCE_MANUAL, "HOU", 2),
        ],
    ),
    _fixed_obj(
        "O2",
        "Admin work",
        50,
        2,
        [
            _fixed_kr(
                "O2.1",
                "Completion of sectional committee action plan activities",
                15,
                KRT.EVIDENCE_REVIEWER,
                "COMMITTEE_HEAD",
                1,
            ),
            _fixed_kr(
                "O2.2",
                "Identification and communication of laboratory needs",
                20,
                KRT.EVIDENCE_MANUAL,
                "HOU",
                2,
            ),
            _fixed_kr(
                "O2.3",
                "Manage task assigned by Chief Technician",
                15,
                KRT.EVIDENCE_REVIEWER,
                "CHIEF_T",
                3,
            ),
        ],
    ),
    _optional_pool_obj(
        "O3",
        "Initiatives contributing to Section's development",
        20,
        20,
        3,
        list(SHARED_OPTIONAL_KR_POOL),
    ),
]

ROLE_TEMPLATE_SEED = [
    {
        "key": KEY_LECTURER,
        "title": "Lecturer",
        "description": "Predefined action plan for academic lecturers.",
        "active": True,
        "sort_order": 1,
        "objectives": _LECTURER_OBJECTIVES,
    },
    {
        "key": KEY_INSTRUCTOR_ASSISTANT_INSTRUCTOR_TECHNICIAN,
        "title": "Instructor / Assistant Instructor / Technicians",
        "description": "Predefined action plan for instructors, assistant instructors, and technicians.",
        "active": True,
        "sort_order": 2,
        "objectives": _INSTRUCTOR_OBJECTIVES,
    },
    {
        "key": KEY_PC_CT_HEAD_COMMITTEE,
        "title": "PC / CT / Head of Committee",
        "description": "Predefined action plan for program coordinators, course tutors, and committee heads.",
        "active": True,
        "sort_order": 3,
        "objectives": _PC_CT_OBJECTIVES,
    },
    {
        "key": KEY_SPECIALIST,
        "title": "Specialist",
        "description": "Predefined action plan for specialist staff.",
        "active": True,
        "sort_order": 4,
        "objectives": _SPECIALIST_OBJECTIVES,
    },
]

SEED_ROLE_TEMPLATE_KEYS = {item["key"] for item in ROLE_TEMPLATE_SEED}
