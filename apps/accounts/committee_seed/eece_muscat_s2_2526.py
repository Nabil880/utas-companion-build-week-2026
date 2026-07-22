"""
Fictionalized EECE committee/coordinator structural sample - Semester 2 2025-2026.

The public Build Week repository preserves the original role and reconciliation
shape while using demonstration-only identities. Membership apply is out of
scope for CR-1A; names are stored for reconciliation only.
"""

from apps.accounts.models import CommitteeDefinition
from apps.accounts.committee_seed.metadata import committee_member, coordinator_holder, lab_holder_entry

SCOPE = {
    "branch": "Muscat",
    "unit": "Electrical, Electronics & Computer Engineering",
    "department": "Engineering & Technology",
    "academic_period": "Semester 2 2025-2026",
}

DEFINITIONS = [
    {
        "key": "QUALITY_ASSURANCE_COMMITTEE",
        "display_name": "Quality Assurance Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 10,
        "aliases": ["QA Committee", "Quality Assurance", "Quality Assurance Committee", "QAC"],
    },
    {
        "key": "RESEARCH_CONSULTANCY_INDUSTRIAL_INNOVATION_COMMITTEE",
        "display_name": "Research & Consultancy Committee and Industrial Innovation",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 20,
        "aliases": [
            "Research & Consultancy Committee and Industrial innovation",
            "Research & Consultancy Committee",
            "RC Committee",
        ],
    },
    {
        "key": "STAFF_DEVELOPMENT_COMMITTEE",
        "display_name": "Staff Development Committee (Human Resources)",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 30,
        "aliases": ["Staff Development Committee", "SDC(HR)", "SDC"],
    },
    {
        "key": "ASSESSMENT_COMMITTEE",
        "display_name": "Assessment Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 40,
        "aliases": ["Assessment Committee", "AC"],
    },
    {
        "key": "CURRICULUM_COMMITTEE",
        "display_name": "Curriculum Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 50,
        "aliases": ["Curriculum Committee", "CC"],
    },
    {
        "key": "ADVISING_REGISTRATION_COMMITTEE",
        "display_name": "Advising and Registration Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 60,
        "aliases": ["Advising & Registration Committee", "ARC"],
    },
    {
        "key": "PROJECT_COMMITTEE",
        "display_name": "Project Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 70,
        "aliases": ["PRC"],
    },
    {
        "key": "PHYSICAL_RESOURCES_COMMITTEE",
        "display_name": "Physical Resources Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 80,
    },
    {
        "key": "COMMUNITY_SERVICES_ENGAGEMENT_COMMITTEE",
        "display_name": "Community Services & Engagement Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 90,
        "aliases": [
            "Community Services & Continuing Education (CS&CE) Committee",
            "CECS Committee",
            "CECS",
        ],
    },
    {
        "key": "RISK_HEALTH_SAFETY_COMMITTEE",
        "display_name": "Risk, Health and Safety Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 100,
        "aliases": ["RHSC", "Risk, Health, and Safety Committee"],
    },
    {
        "key": "OJT_COORDINATORS",
        "display_name": "On the Job Training (OJT) Coordinators",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 110,
        "aliases": ["OJT Coordinators"],
    },
    {
        "key": "DIPLOMA_FIRST_YEAR_COMMITTEE",
        "display_name": "Diploma First Year Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 120,
    },
    {
        "key": "DEPARTMENT_EVENTS_COORDINATOR",
        "display_name": "Department Events Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 130,
    },
    {
        "key": "FINAL_EXAM_SUPERVISORY_COMMITTEE",
        "display_name": "Final Exam Supervisory Committee (FESC)",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 140,
        "aliases": ["Final Exam Supervisory Committee", "FESC"],
    },
    {
        "key": "MEDIA_COORDINATOR",
        "display_name": "Media Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 150,
    },
    {
        "key": "ENGINEERING_CLUB_COORDINATOR",
        "display_name": "Engineering Club Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 160,
    },
    {
        "key": "ACADEMIC_EQUIVALENCY_COORDINATOR",
        "display_name": "Academic Equivalency Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 170,
        "aliases": ["Academic Equivalency Coordinator"],
    },
    {
        "key": "TIMETABLE_COORDINATION_COMMITTEE",
        "display_name": "Timetable Coordination Committee",
        "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
        "default_scope_level": "UNIT",
        "sort_order": 180,
        "aliases": ["Timetabling Committee", "Timetable Coordination Committee"],
    },
    {
        "key": "E_LEARNING_COORDINATOR",
        "display_name": "E-Learning Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 190,
        "aliases": ["E-Learing Coordinator", "E-Learning Coordinator"],
    },
    {
        "key": "HUAWEI_ICT_COORDINATOR",
        "display_name": "Huawei ICT Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 200,
        "aliases": ["Huawei ICT coordinator"],
    },
    {
        "key": "CISCO_COORDINATOR",
        "display_name": "CISCO Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 210,
    },
    {
        "key": "UNIT_COORDINATOR",
        "display_name": "Unit Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 220,
    },
    {
        "key": "EJADA_COORDINATOR",
        "display_name": "EJADA Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 230,
    },
    {
        "key": "PROGRAM_COORDINATOR",
        "display_name": "Program Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 240,
        "aliases": ["Program Coordinators"],
    },
    {
        "key": "SPECIALISATION_DEPUTY_PROGRAM_COORDINATOR",
        "display_name": "Specialisation Deputy Program Coordinator",
        "definition_kind": CommitteeDefinition.KIND_COORDINATOR,
        "default_scope_level": "UNIT",
        "sort_order": 250,
        "aliases": ["Specialization Deputy Program Coordinators"],
    },
    {
        "key": "LAB_INCHARGE",
        "display_name": "Lab In-Charge",
        "definition_kind": CommitteeDefinition.KIND_LAB_INCHARGE,
        "default_scope_level": "UNIT",
        "sort_order": 260,
        "aliases": ["Lab in-charge", "Lab In-Charge"],
    },
]

COMMITTEE_ASSIGNMENTS = [
    {
        "definition_key": "QUALITY_ASSURANCE_COMMITTEE",
        "members": [
            committee_member("Mr. Demo Committee Person 001", role="HEAD", designation="Dept QAC Head"),
            committee_member("Dr. Demo Committee Person 002", role="MEMBER", designation="QAC Head"),
            committee_member("Dr. Demo Committee Person 003"),
            committee_member("Mr. Demo Committee Person 004"),
            committee_member("Ms. Demo Committee Person 005"),
            committee_member("Mr. Demo Committee Person 006"),
            committee_member("Mr. Demo Committee Person 007"),
        ],
    },
    {
        "definition_key": "RESEARCH_CONSULTANCY_INDUSTRIAL_INNOVATION_COMMITTEE",
        "members": [
            committee_member("Dr. Demo Committee Person 008", role="HEAD", designation="Dept. RC Head"),
            committee_member("Dr. Demo Committee Person 009", role="MEMBER", designation="RC Head"),
            committee_member("Dr. Demo Committee Person 010"),
            committee_member("Dr. Demo Committee Person 011"),
            committee_member("Dr. Demo Committee Person 012"),
        ],
    },
    {
        "definition_key": "STAFF_DEVELOPMENT_COMMITTEE",
        "members": [
            committee_member("Mr. Demo Committee Person 013", role="HEAD", designation="SDC(HR) Head"),
            committee_member("Dr. Demo Committee Person 014"),
            committee_member("Dr. Demo Committee Person 015"),
            committee_member("Ms. Demo Committee Person 016"),
            committee_member("Ms. Demo Committee Person 017"),
        ],
    },
    {
        "definition_key": "ASSESSMENT_COMMITTEE",
        "members": [
            committee_member("Mr. Demo Committee Person 018", role="HEAD", designation="AC Head"),
            committee_member("Dr. Demo Committee Person 019"),
            committee_member("Mr. Demo Committee Person 020"),
            committee_member("Mr. Demo Committee Person 001"),
            committee_member("Dr. Demo Committee Person 021"),
            committee_member("Dr. Demo Committee Person 022"),
            committee_member("Dr. Demo Committee Person 023"),
            committee_member("Dr. Demo Committee Person 024"),
            committee_member("Mr. Demo Committee Person 025"),
        ],
    },
    {
        "definition_key": "CURRICULUM_COMMITTEE",
        "members": [
            committee_member("Ms. Demo Committee Person 026", role="HEAD", designation="CC Head"),
            committee_member("Mr. Demo Committee Person 027"),
            committee_member("Mr. Demo Committee Person 028"),
            committee_member("Mr. Demo Committee Person 029"),
            committee_member("Dr. Demo Committee Person 030"),
            committee_member("Mr. Demo Committee Person 031"),
        ],
    },
    {
        "definition_key": "ADVISING_REGISTRATION_COMMITTEE",
        "members": [
            committee_member("Dr. Demo Committee Person 032", role="HEAD", designation="ARC Head"),
            committee_member("Dr. Demo Committee Person 033", role="MEMBER", designation="Deputy (SPC)"),
            committee_member("Mr. Demo Committee Person 034"),
            committee_member("Mr. Demo Committee Person 006"),
            committee_member("Mr. Demo Committee Person 035"),
            committee_member("Mr. Demo Committee Person 036"),
            committee_member("Dr. Demo Committee Person 037"),
        ],
    },
    {
        "definition_key": "PROJECT_COMMITTEE",
        "members": [
            committee_member("Mr. Demo Committee Person 038", role="HEAD", designation="PRC Head"),
            committee_member("Mr. Demo Committee Person 039"),
            committee_member("Ms. Demo Committee Person 040"),
            committee_member("Mr. Demo Committee Person 041"),
            committee_member("Mr. Demo Committee Person 042"),
            committee_member("Mr. Demo Committee Person 043"),
        ],
    },
    {
        "definition_key": "COMMUNITY_SERVICES_ENGAGEMENT_COMMITTEE",
        "members": [
            committee_member("Dr. Demo Committee Person 044", role="HEAD", designation="Dept. CECS Head"),
            committee_member("Ms. Demo Committee Person 045", role="MEMBER", designation="CECS Head"),
            committee_member("Mr. Demo Committee Person 046"),
            committee_member("Mr. Demo Committee Person 047"),
            committee_member("Ms. Demo Committee Person 048"),
            committee_member("Mr. Demo Committee Person 049"),
            committee_member("Mr. Demo Committee Person 050"),
        ],
    },
    {
        "definition_key": "RISK_HEALTH_SAFETY_COMMITTEE",
        "members": [
            committee_member("Mr. Demo Committee Person 051", role="HEAD", designation="Dept. RHSC Head"),
            committee_member("Mr. Demo Committee Person 052", role="MEMBER", designation="RHSC Head"),
            committee_member("Dr. Demo Committee Person 033"),
            committee_member("Dr. Demo Committee Person 053"),
            committee_member("Mr. Demo Committee Person 031"),
            committee_member("Mr. Demo Committee Person 054"),
            committee_member("Mr. Demo Committee Person 055"),
        ],
    },
    {
        "definition_key": "OJT_COORDINATORS",
        "members": [
            committee_member("Mr. Demo Committee Person 056", role="HEAD", designation="Sectional Coordinator"),
            committee_member("Mr. Demo Committee Person 057"),
            committee_member("Mr. Demo Committee Person 058"),
        ],
    },
    {
        "definition_key": "DIPLOMA_FIRST_YEAR_COMMITTEE",
        "members": [
            committee_member("Dr. Demo Committee Person 012", role="HEAD", designation="Sectional Coordinator"),
        ],
    },
    {
        "definition_key": "TIMETABLE_COORDINATION_COMMITTEE",
        "members": [
            committee_member("Mr. Demo Committee Person 047", role="HEAD", designation="Sectional Coordinator"),
            committee_member("Mr. Demo Committee Person 059", role="MEMBER", designation="Deputy Section Coordinator"),
        ],
    },
]

COORDINATOR_HOLDERS = [
    coordinator_holder(definition_key="UNIT_COORDINATOR", name="Mr. Demo Committee Person 060"),
    coordinator_holder(definition_key="EJADA_COORDINATOR", name="Ms. Demo Committee Person 045"),
    coordinator_holder(definition_key="PROGRAM_COORDINATOR", name="Dr. Demo Committee Person 012"),
    coordinator_holder(definition_key="PROGRAM_COORDINATOR", name="Ms. Demo Committee Person 061"),
    coordinator_holder(
        definition_key="SPECIALISATION_DEPUTY_PROGRAM_COORDINATOR",
        name="Ms. Demo Committee Person 045",
        specialisation="Computer Engineering",
    ),
    coordinator_holder(
        definition_key="SPECIALISATION_DEPUTY_PROGRAM_COORDINATOR",
        name="Dr. Demo Committee Person 008",
        specialisation="Electrical Power Engineering",
    ),
    coordinator_holder(
        definition_key="SPECIALISATION_DEPUTY_PROGRAM_COORDINATOR",
        name="Dr. Demo Committee Person 002",
        specialisation="Electronics & Communications Eng.",
    ),
    coordinator_holder(definition_key="DEPARTMENT_EVENTS_COORDINATOR", name="Mr. Demo Committee Person 062"),
    coordinator_holder(definition_key="MEDIA_COORDINATOR", name="Mr. Demo Committee Person 020"),
    coordinator_holder(definition_key="MEDIA_COORDINATOR", name="Mr. Demo Committee Person 063"),
    coordinator_holder(
        definition_key="ENGINEERING_CLUB_COORDINATOR",
        name="Mr. Demo Committee Person 064",
    ),
    coordinator_holder(
        definition_key="ACADEMIC_EQUIVALENCY_COORDINATOR",
        name="All Specialisation Program Coordinators",
        note="Placeholder group entry from the structural sample",
    ),
    coordinator_holder(definition_key="E_LEARNING_COORDINATOR", name="Dr. Demo Committee Person 037"),
    coordinator_holder(
        definition_key="E_LEARNING_COORDINATOR",
        name="Mr. Demo Committee Person 065",
        designation="Deputy",
    ),
    coordinator_holder(definition_key="HUAWEI_ICT_COORDINATOR", name="Mr. Demo Committee Person 065"),
    coordinator_holder(definition_key="CISCO_COORDINATOR", name="Mr. Demo Committee Person 029"),
]

LAB_INCHARGES = [
    lab_holder_entry(lab_description="Electrical Workshop", room="CE004", holders=["Demo Committee Person 066"]),
    lab_holder_entry(lab_description="Electrical Skills", room="CE004A", holders=["Demo Committee Person 062"]),
    lab_holder_entry(lab_description="Switch Gear and Protection", room="CE005", holders=["Demo Committee Person 067"]),
    lab_holder_entry(
        lab_description="Machines and Drives",
        room="CE008",
        holders=["Demo Committee Person 068 + Mr. Demo Committee Person 049"],
        source_cell="Demo Committee Person 068 + Mr. Demo Committee Person 049",
    ),
    lab_holder_entry(
        lab_description="Electrical Power System",
        room="CE010",
        holders=["Demo Committee Person 069 + Mr. Demo Committee Person 043"],
        source_cell="Demo Committee Person 069 + Mr. Demo Committee Person 043",
    ),
    lab_holder_entry(lab_description="High Voltage Lab", room="CE013A", holders=["Demo Committee Person 060"]),
    lab_holder_entry(lab_description="Project Lab", room="CE101", holders=["Mr. Demo Committee Person 055"]),
    lab_holder_entry(lab_description="Computer Organization", room="CE102", holders=["Demo Committee Person 070"]),
    lab_holder_entry(
        lab_description="Computer Engineering Lab",
        room="CE104",
        holders=["Demo Committee Person 071 + Demo Committee Person 072"],
        source_cell="Demo Committee Person 071 + Demo Committee Person 072",
    ),
    lab_holder_entry(lab_description="PCB Lab", room="CE105", holders=["Mr. Demo Committee Person 055"]),
    lab_holder_entry(
        lab_description="Electronics Workshop",
        room="CE107",
        holders=["Demo Committee Person 073 + Demo Committee Person 035"],
        source_cell="Demo Committee Person 073 + Demo Committee Person 035",
    ),
    lab_holder_entry(
        lab_description="Electronics Lab",
        room="CE108",
        holders=["Demo Committee Person 074 + Demo Committee Person 040"],
        source_cell="Demo Committee Person 074 + Demo Committee Person 040",
    ),
    lab_holder_entry(lab_description="AI and Robotics Lab", room="CE011", holders=["Demo Committee Person 075"]),
    lab_holder_entry(lab_description="Telecom Lab", room="CE115", holders=["Demo Committee Person 007"]),
    lab_holder_entry(lab_description="Simulation/Power Electronics", room="CE120", holders=["Demo Committee Person 054"]),
    lab_holder_entry(lab_description="Drons Lab", room="CE017", holders=["Mr. Demo Committee Person 050"]),
    lab_holder_entry(
        lab_description="Store",
        room="CE117",
        holders=["Mr. Demo Committee Person 049 + Mr. Demo Committee Person 043"],
        source_cell="Mr. Demo Committee Person 049 + Mr. Demo Committee Person 043",
    ),
]
