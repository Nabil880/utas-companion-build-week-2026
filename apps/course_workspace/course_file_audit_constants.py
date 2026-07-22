"""COURSE-WORKSPACE-H2C-A — fixed Course File Audit checklist contract (cf01–cf16)."""

from __future__ import annotations

from dataclasses import dataclass

# --- System / reviewer status values ---

SYSTEM_PENDING = "PENDING"
SYSTEM_AVAILABLE = "AVAILABLE"
SYSTEM_NOT_OK = "NOT_OK"
SYSTEM_COMING_NEXT = "COMING_NEXT"
SYSTEM_NOT_APPLICABLE = "NOT_APPLICABLE"

SYSTEM_STATUS_CHOICES = (
    (SYSTEM_PENDING, "Pending"),
    (SYSTEM_AVAILABLE, "Available"),
    (SYSTEM_NOT_OK, "Not OK"),
    (SYSTEM_COMING_NEXT, "Coming next"),
    (SYSTEM_NOT_APPLICABLE, "Not applicable"),
)

REVIEWER_BLANK = "BLANK"
REVIEWER_CHECKED = "CHECKED"
REVIEWER_NOT_OK = "NOT_OK"
REVIEWER_NA = "NA"

REVIEWER_RESULT_CHOICES = (
    (REVIEWER_BLANK, "Blank"),
    (REVIEWER_CHECKED, "Checked"),
    (REVIEWER_NOT_OK, "Not OK"),
    (REVIEWER_NA, "N/A"),
)

# --- Audit record status ---

AUDIT_DRAFT = "DRAFT"
AUDIT_IN_REVIEW = "IN_REVIEW"
AUDIT_RETURNED = "RETURNED"
AUDIT_COMPLETED = "COMPLETED"
AUDIT_ACKNOWLEDGED = "ACKNOWLEDGED"
AUDIT_ARCHIVED = "ARCHIVED"

AUDIT_STATUS_CHOICES = (
    (AUDIT_DRAFT, "Draft"),
    (AUDIT_IN_REVIEW, "In review"),
    (AUDIT_RETURNED, "Returned"),
    (AUDIT_COMPLETED, "Completed"),
    (AUDIT_ACKNOWLEDGED, "Acknowledged"),
    (AUDIT_ARCHIVED, "Archived"),
)

# --- Readiness adapter keys ---

ADAPTER_STAFF_TIMETABLE = "staff_timetable"
ADAPTER_APPROVED_CDP = "approved_cdp"
ADAPTER_APPROVED_CGA = "approved_cga"
ADAPTER_APPROVED_EXAM_MODERATION = "approved_exam_moderation"
ADAPTER_COMPLETED_COURSE_AUDIT = "completed_course_audit"
ADAPTER_COURSE_AUDIT_MATERIAL_UPDATED = "course_audit_material_updated_criterion"
ADAPTER_COURSE_DELIVERY_FOLLOWUP = "course_delivery_followup"
ADAPTER_ELEARNING_VERIFICATION = "elearning_verification"
ADAPTER_ATTENDANCE_SELF_ASSESSMENT = "attendance_self_assessment"
ADAPTER_OVERALL_COURSE_FILE = "overall_course_file"
ADAPTER_MANUAL_PENDING = "manual_pending"
ADAPTER_COMING_NEXT = "coming_next"

# Course Audit: closest existing criterion for “Course material is updated”.
# Stored as PC criterion ``updated_vs_previous`` (below/meet/above), not a CC Yes/No row.
COURSE_AUDIT_MATERIAL_UPDATED_CRITERION = "updated_vs_previous"

# Central Audit Log actions
AUDIT_COURSE_FILE_AUDIT_CREATED = "COURSE_FILE_AUDIT_CREATED"
AUDIT_COURSE_FILE_AUDIT_UPDATED = "COURSE_FILE_AUDIT_UPDATED"
AUDIT_COURSE_FILE_AUDIT_COMPLETED = "COURSE_FILE_AUDIT_COMPLETED"
AUDIT_COURSE_FILE_AUDIT_ACKNOWLEDGED = "COURSE_FILE_AUDIT_ACKNOWLEDGED"

# --- H2C-A-D: staff-facing deprecation + evidence score ---

# cf16 / item 8 is hidden from the staff-facing Courses QA table (the official
# template is being updated to drop item 8). It remains in the internal contract
# and persisted CourseFileAuditItem rows for backward compatibility, and is
# EXCLUDED from the evidence score. Future Course File Audit DOCX must not emit
# cf16 unless the official template still contains item 8.
STAFF_HIDDEN_ITEM_KEYS: frozenset[str] = frozenset({"cf16"})
DEPRECATED_ITEM_KEYS: frozenset[str] = frozenset({"cf16"})

# Attendance self-assessment (cf04–cf08): item_key -> model field name.
ATTENDANCE_ITEM_FIELDS: dict[str, str] = {
    "cf04": "cf04_attendance_record",
    "cf05": "cf05_classroom_attendance",
    "cf06": "cf06_cims_uploaded_regularly",
    "cf07": "cf07_cims_sample_available",
    "cf08": "cf08_warning_letters",
}
ATTENDANCE_ITEM_KEYS: tuple[str, ...] = tuple(ATTENDANCE_ITEM_FIELDS.keys())
# Only Warning letters (cf08) may be marked Not applicable.
ATTENDANCE_NA_ITEM_KEYS: frozenset[str] = frozenset({"cf08"})

ATTENDANCE_BLANK = "BLANK"
ATTENDANCE_YES = "YES"
ATTENDANCE_NO = "NO"
ATTENDANCE_NA = "NA"

AUDIT_ATTENDANCE_SELF_ASSESSMENT_CREATED = "COURSE_ATTENDANCE_SELF_ASSESSMENT_CREATED"
AUDIT_ATTENDANCE_SELF_ASSESSMENT_UPDATED = "COURSE_ATTENDANCE_SELF_ASSESSMENT_UPDATED"

# --- Evidence score (H2C-A-D) ---
#
# Five major rows × 15 + ten minor rows × 2.5 = 100. cf16 excluded.
SCORE_WEIGHTS: dict[str, float] = {
    # Major evidence rows
    "cf01": 15.0,
    "cf02": 15.0,
    "cf09": 15.0,
    "cf10": 15.0,
    "cf11": 15.0,
    # Minor evidence rows
    "cf03": 2.5,
    "cf04": 2.5,
    "cf05": 2.5,
    "cf06": 2.5,
    "cf07": 2.5,
    "cf08": 2.5,
    "cf12": 2.5,
    "cf13": 2.5,
    "cf14": 2.5,
    "cf15": 2.5,
}
SCORE_TOTAL = 100.0

RESULT_EXCEED = "Exceed Expectations"
RESULT_MEET = "Meet Expectations"
RESULT_BELOW = "Below Expectations"

SCORE_BAND_EXCEED_MIN = 92.5
SCORE_BAND_MEET_MIN = 82.5

ITEM_KEY_CHOICES = tuple((f"cf{i:02d}", f"cf{i:02d}") for i in range(1, 17))
ITEM_KEYS: tuple[str, ...] = tuple(k for k, _ in ITEM_KEY_CHOICES)


@dataclass(frozen=True)
class CourseFileAuditRowDef:
    item_key: str
    official_number: str
    label: str
    source_hint: str
    readiness_adapter: str


COURSE_FILE_AUDIT_ROW_DEFS: tuple[CourseFileAuditRowDef, ...] = (
    CourseFileAuditRowDef(
        "cf01",
        "1",
        "Staff Timetable",
        "Comes from the approved Staff Semester Timetable.",
        ADAPTER_STAFF_TIMETABLE,
    ),
    CourseFileAuditRowDef(
        "cf02",
        "2",
        "Approved CDP",
        "Comes from CDP Builder.",
        ADAPTER_APPROVED_CDP,
    ),
    CourseFileAuditRowDef(
        "cf03",
        "2.1",
        "Course Delivery Follow-up",
        "Bi-weekly actual topic delivery against the approved CDP topic plan.",
        ADAPTER_COURSE_DELIVERY_FOLLOWUP,
    ),
    CourseFileAuditRowDef(
        "cf04",
        "3",
        "Attendance Record",
        "Staff self-assessment.",
        ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
    ),
    CourseFileAuditRowDef(
        "cf05",
        "3.1",
        "Classroom attendance",
        "Staff self-assessment.",
        ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
    ),
    CourseFileAuditRowDef(
        "cf06",
        "3.2",
        "Attendance uploaded in CIMS regularly",
        "Staff self-assessment.",
        ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
    ),
    CourseFileAuditRowDef(
        "cf07",
        "3.3",
        "Sample of class attendance uploaded in CIMS per class",
        "Staff self-assessment.",
        ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
    ),
    CourseFileAuditRowDef(
        "cf08",
        "3.4",
        "Warning letters",
        "Staff self-assessment.",
        ADAPTER_ATTENDANCE_SELF_ASSESSMENT,
    ),
    CourseFileAuditRowDef(
        "cf09",
        "4",
        "Marks Record",
        "Approved Course Grade Analysis for this course/term/branch.",
        ADAPTER_APPROVED_CGA,
    ),
    CourseFileAuditRowDef(
        "cf10",
        "5",
        "Assessment Files",
        "Approved Exam Moderation (required Mid/Final) for this course/term/branch.",
        ADAPTER_APPROVED_EXAM_MODERATION,
    ),
    CourseFileAuditRowDef(
        "cf11",
        "6",
        "Course Material",
        "Completed Course Audit for this course/term/branch.",
        ADAPTER_COMPLETED_COURSE_AUDIT,
    ),
    CourseFileAuditRowDef(
        "cf12",
        "6.1",
        "Course material is updated",
        "Course Audit PC criterion updated_vs_previous (material update vs previous).",
        ADAPTER_COURSE_AUDIT_MATERIAL_UPDATED,
    ),
    CourseFileAuditRowDef(
        "cf13",
        "7",
        "Usage of e-learning",
        "Student verification.",
        ADAPTER_ELEARNING_VERIFICATION,
    ),
    CourseFileAuditRowDef(
        "cf14",
        "7.1",
        "CDP and course materials",
        "Student verification.",
        ADAPTER_ELEARNING_VERIFICATION,
    ),
    CourseFileAuditRowDef(
        "cf15",
        "7.2",
        "Student Marks",
        "Student verification.",
        ADAPTER_ELEARNING_VERIFICATION,
    ),
    CourseFileAuditRowDef(
        "cf16",
        "8",
        "Satisfactory Organization & Presentation of Course File",
        "Overall Course File evidence completion.",
        ADAPTER_OVERALL_COURSE_FILE,
    ),
)

ROW_DEF_BY_KEY: dict[str, CourseFileAuditRowDef] = {
    row.item_key: row for row in COURSE_FILE_AUDIT_ROW_DEFS
}

assert len(COURSE_FILE_AUDIT_ROW_DEFS) == 16
assert tuple(r.item_key for r in COURSE_FILE_AUDIT_ROW_DEFS) == ITEM_KEYS
