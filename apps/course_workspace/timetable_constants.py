"""Staff Semester Timetable constants (COURSE-WORKSPACE-H2B-B)."""

from __future__ import annotations

# Statuses (mirror StaffSemesterTimetable.Status)
STATUS_DRAFT = "DRAFT"
STATUS_REVISION_DRAFT = "REVISION_DRAFT"
STATUS_SUBMITTED = "SUBMITTED"
STATUS_RETURNED = "RETURNED"
STATUS_APPROVED = "APPROVED"
STATUS_ARCHIVED = "ARCHIVED"

EDITABLE_STATUSES = frozenset(
    {STATUS_DRAFT, STATUS_REVISION_DRAFT, STATUS_RETURNED}
)
SUBMITTABLE_STATUSES = frozenset(
    {STATUS_DRAFT, STATUS_REVISION_DRAFT, STATUS_RETURNED}
)

# Weekdays (Sun–Thu institutional week)
DAY_SUN = "SUN"
DAY_MON = "MON"
DAY_TUE = "TUE"
DAY_WED = "WED"
DAY_THU = "THU"

WEEKDAY_CHOICES = (
    (DAY_SUN, "Sunday"),
    (DAY_MON, "Monday"),
    (DAY_TUE, "Tuesday"),
    (DAY_WED, "Wednesday"),
    (DAY_THU, "Thursday"),
)

DAY_LABELS = {
    DAY_SUN: "Sunday",
    DAY_MON: "Monday",
    DAY_TUE: "Tuesday",
    DAY_WED: "Wednesday",
    DAY_THU: "Thursday",
}

# Grid: 08:00–18:00 in 30-minute slots
GRID_START_MINUTES = 8 * 60  # 480
GRID_END_MINUTES = 18 * 60  # 1080
GRID_SLOT_MINUTES = 30

# Audit actions
AUDIT_STAFF_TIMETABLE_CREATED = "STAFF_TIMETABLE_CREATED"
AUDIT_STAFF_TIMETABLE_UPDATED = "STAFF_TIMETABLE_UPDATED"
AUDIT_STAFF_TIMETABLE_SUBMITTED = "STAFF_TIMETABLE_SUBMITTED"
AUDIT_STAFF_TIMETABLE_RETURNED = "STAFF_TIMETABLE_RETURNED"
AUDIT_STAFF_TIMETABLE_APPROVED = "STAFF_TIMETABLE_APPROVED"
AUDIT_STAFF_TIMETABLE_REVISION_STARTED = "STAFF_TIMETABLE_REVISION_STARTED"
AUDIT_STAFF_TIMETABLE_DOCX_GENERATED = "STAFF_TIMETABLE_DOCX_GENERATED"

# Official DOCX template (under MEDIA_ROOT / course_workspace_templates/)
STAFF_TIMETABLE_DOCX_TEMPLATE_FILENAME = (
    "utas_timetable_template_sem2_2025_26.docx"
)

DOCX_NOT_APPROVED_MESSAGE = (
    "Official timetable generation is available after the timetable is approved."
)
DOCX_UNDER_REVISION_MESSAGE = (
    "This timetable is under revision. "
    "Generate the official timetable again after approval."
)
DOCX_READY_HELPER = "The official DOCX is ready."
DOCX_WILL_GENERATE_HELPER = "The official DOCX will be generated when opened."
DOCX_WILL_REFRESH_HELPER = (
    "The official timetable will be refreshed before download."
)
DOCX_PRE_SIGNATURE_WARNING = (
    "This timetable was approved before signature capture was introduced."
)
STAFF_TIMETABLE_DOCX_GENERATOR_VERSION = "h2bh_signatures_v4"
# Left-band staff name should stay prominent (matches department header weight).
STAFF_TIMETABLE_DOCX_STAFF_NAME_FONT_PT = 20.0
STAFF_TIMETABLE_SIGNATURE_MAX_BYTES = 2 * 1024 * 1024
STAFF_TIMETABLE_SIGNATURE_REQUIRED_MESSAGE = (
    "Draw or upload a signature before continuing."
)
STAFF_TIMETABLE_SIGNATURE_INVALID_MESSAGE = (
    "Signature must be a PNG or JPEG image."
)
REVISION_HELPER_MESSAGE = (
    "If sections or schedule details have changed, start a revision. "
    "The revised timetable must be submitted and approved again."
)
REVISION_IN_PROGRESS_HELPER = (
    "This timetable is being revised and must be approved again."
)
DOCX_TEMPLATE_MISSING_MESSAGE = (
    "The official staff timetable template is not available. "
    "Please contact the system administrator."
)
DOCX_ONE_PAGE_WARNING = (
    "This timetable may exceed one page because it includes additional course "
    "rows or dense grid content. Please review the generated DOCX visually."
)
DOCX_WORKLOAD_OVERFLOW_WARNING = (
    "The official timetable may exceed one page because it contains many "
    "workload rows. Please review the generated DOCX visually."
)
LONG_COURSE_TITLE_CHARS = 48
DENSE_GRID_BLOCK_THRESHOLD = 8
WORKLOAD_OVERFLOW_ROW_THRESHOLD = 10
TEMPLATE_STATIC_COURSE_ROWS = 2
TEMPLATE_STATIC_WORKLOAD_SLOTS = 4  # course1, course2, project, committee before total
DOCX_TOTAL_WEEKLY_LABEL = "TOTAL WEEKLY WORKLOAD HOURS"

# Official working-hour windows for time in/out (H2B-D-B)
TIME_IN_OUT_OPTIONS = (
    "8:00 AM – 3:00 PM",
    "9:00 AM – 4:00 PM",
    "10:00 AM – 5:00 PM",
    "11:00 AM – 6:00 PM",
)
TIME_IN_OUT_CHOICES = tuple((v, v) for v in TIME_IN_OUT_OPTIONS)

# Grid block types (H2B-D-B)
BLOCK_TYPE_COURSE_SECTION = "COURSE_SECTION"
BLOCK_TYPE_CUSTOM = "CUSTOM"
BLOCK_TYPE_CHOICES = (
    (BLOCK_TYPE_COURSE_SECTION, "Course section"),
    (BLOCK_TYPE_CUSTOM, "Custom activity"),
)
CUSTOM_ACTIVITY_LABEL_MAX = 48

# Staff-facing routing errors
NO_APPROVER_MESSAGE = (
    "No approver is configured for this timetable. "
    "Please contact the system administrator."
)
NO_DEPUTY_PC_MESSAGE = (
    "No Deputy Program Coordinator is configured for this scope. "
    "Please contact the system administrator."
)
GRID_INCOMPLETE_MESSAGE = (
    "Please place all handled sections in the timetable grid before submitting "
    "for approval."
)
GRID_LOCATION_REQUIRED_MESSAGE = (
    "Please enter a room/location for each course-section timetable block "
    "before submitting."
)

# Assigned-courses table help (role-aware; H2B-F)
COURSE_HOURS_HELP_THEORY = (
    "Course hours = theory hours × number of distinct sections. "
    "Practical/lab hours are not included for Coordinator/Lecturer workload."
)
COURSE_HOURS_HELP_PRACTICAL = (
    "Course hours = practical hours × number of distinct sections."
)
HOURS_COLUMN_THEORY = "Theory hours"
HOURS_COLUMN_PRACTICAL = "Practical hours"
PRACTICAL_HOURS_NOT_CONFIGURED = "Practical hours not configured"
