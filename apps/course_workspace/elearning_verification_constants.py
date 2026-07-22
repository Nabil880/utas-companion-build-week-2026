"""COURSE-WORKSPACE-H2C-A-C — Student E-learning Verification (cf13/cf14/cf15) contract.

Students verify actual e-learning / MS Teams usage via three independent Yes/No
questions. Each question maps to one Course File Audit checklist row.
"""

from __future__ import annotations

# --- Verification record status ---

VERIFICATION_NOT_OPEN = "NOT_OPEN"
VERIFICATION_OPEN = "OPEN"
VERIFICATION_CLOSED = "CLOSED"

VERIFICATION_STATUS_CHOICES = (
    (VERIFICATION_NOT_OPEN, "Not open"),
    (VERIFICATION_OPEN, "Open"),
    (VERIFICATION_CLOSED, "Closed"),
)

# --- Threshold + timing rules ---

MIN_UNIQUE_RESPONSES = 5
YES_THRESHOLD_PERCENT = 70
# Week 10 opens 9 weeks after Week 1 start (week1_start_date + 9 weeks).
WEEK10_OFFSET_WEEKS = 9

# --- Questions (order matters; maps 1:1 to cf13/cf14/cf15) ---

QUESTION_KEYS = ("q1", "q2", "q3")

QUESTION_TEXT = {
    "q1": (
        "Is the course using e-learning or Microsoft Teams for course "
        "communication and learning activities?"
    ),
    "q2": (
        "Are the CDP and course materials available on e-learning or "
        "Microsoft Teams?"
    ),
    "q3": (
        "Are student marks or assessment results shared through e-learning, "
        "Microsoft Teams, or another official course channel?"
    ),
}

# question key -> Course File Audit item key
QUESTION_ITEM_MAP = {
    "q1": "cf13",
    "q2": "cf14",
    "q3": "cf15",
}
ITEM_QUESTION_MAP = {v: k for k, v in QUESTION_ITEM_MAP.items()}

# --- Central Audit Log actions (staff/manager lifecycle only) ---

AUDIT_ELEARNING_VERIFICATION_CREATED = "COURSE_ELEARNING_VERIFICATION_CREATED"
AUDIT_ELEARNING_VERIFICATION_OPENED = "COURSE_ELEARNING_VERIFICATION_OPENED"
AUDIT_ELEARNING_VERIFICATION_CLOSED = "COURSE_ELEARNING_VERIFICATION_CLOSED"
