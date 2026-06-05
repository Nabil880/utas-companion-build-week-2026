"""
CDP form data structure: defaults and parsing from POST.
All form data is stored in CDPDocument.data (JSON). Model fields course_code, course_title, semester, academic_year are kept in sync.
"""
import copy
import json

# Stored in doc.data; non-superusers cannot change these via POST (enforced in apply_catalog_field_lock_to_parsed).
CATALOG_LOCKED_DOC_DATA_KEYS = (
    "credit_hours",
    "course_level",
    "contact_hours_total",
    "contact_hours_theory",
    "contact_hours_practical",
    "passing_grade",
    "prerequisites",
    "course_type",
    "course_description",
    "course_objectives",
    "clos",
)


def default_cdp_data():
    return {
        "credit_hours": "",
        "course_level": "",
        "contact_hours_total": "",
        "contact_hours_theory": "",
        "contact_hours_practical": "",
        "semester_term": "",
        "passing_grade": "",
        "prerequisites": "",
        "course_type": [],
        "date_of_submission": "",
        "faculty": [],
        "course_description": "",
        "course_objectives": [],
        "clos": [],
        "weekly_theory": [],
        "weekly_practical": [],
        "references_textbooks": "",
        "references_books": "",
        "references_web": "",
        "references_software": "",
        "references_hardware": "",
        "assessments_theory": [],
        "assessments_practical": [],
        "prepared_by": [],
        "approval": {},
        "approved_by_user_id": "",
    }


def _parse_json_field(post, key, default=None):
    raw = post.get(key)
    if default is None:
        default = []
    if raw is None or raw == "":
        return default if default is not None else []
    try:
        v = json.loads(raw)
        return v if v is not None else default
    except (TypeError, json.JSONDecodeError):
        return default


def _row_default_weekly():
    return {
        "topic": "",
        "contact_hours": "",
        "week_no": "",
        "clos_covered": "",
        "gas_covered": "",
        "methods": "",
        "assessment_methods": "",
    }


def _row_default_assessment():
    return {"no": 1, "component": "", "weightage_percent": "", "clos_covered": ""}


def _row_default_faculty():
    return {
        "staff": "",
        "name": "",
        "room_no": "",
        "office_hours": "",
        "office_extension": "",
        "email": "",
        "schedule": [],
    }


def _row_default_schedule():
    return {"section": "", "days": "", "time": "", "location": "", "tutorial_hours": ""}


def _row_default_prepared_by():
    return {"staff_user_id": "", "staff_name": "", "branch": "", "signature_image": "", "submission_date": ""}


def parse_cdp_post(post):
    """Build data dict from request.POST. Use for both initial (from doc) and from form."""
    data = default_cdp_data()
    data["credit_hours"] = (post.get("credit_hours") or "").strip()
    data["course_level"] = (post.get("course_level") or "").strip()
    data["contact_hours_total"] = (post.get("contact_hours_total") or "").strip()
    data["contact_hours_theory"] = (post.get("contact_hours_theory") or "").strip()
    data["contact_hours_practical"] = (post.get("contact_hours_practical") or "").strip()
    data["semester_term"] = (post.get("semester_term") or "").strip()
    data["passing_grade"] = (post.get("passing_grade") or "").strip()
    data["prerequisites"] = (post.get("prerequisites") or "").strip()
    data["course_type"] = post.getlist("course_type")
    data["course_description"] = (post.get("course_description") or "").strip()
    data["course_objectives"] = [x.strip() for x in post.getlist("course_objectives") if x.strip()]
    data["clos"] = [x.strip() for x in post.getlist("course_clos") if x.strip()]
    data["references_textbooks"] = (post.get("references_textbooks") or "").strip()
    data["references_books"] = (post.get("references_books") or "").strip()
    data["references_web"] = (post.get("references_web") or "").strip()
    data["references_software"] = (post.get("references_software") or "").strip()
    data["references_hardware"] = (post.get("references_hardware") or "").strip()

    data["faculty"] = _parse_json_field(post, "faculty_json", [])
    data["weekly_theory"] = _parse_json_field(post, "weekly_theory_json", [])
    data["weekly_practical"] = _parse_json_field(post, "weekly_practical_json", [])
    data["assessments_theory"] = _parse_json_field(post, "assessments_theory_json", [])
    data["assessments_practical"] = _parse_json_field(post, "assessments_practical_json", [])
    data["prepared_by"] = _parse_json_field(post, "prepared_by_json", [])
    data["approved_by_user_id"] = (post.get("approved_by_user_id") or "").strip()

    return data


# Alpine fills these on submit; if a field is missing or blank (JS error, double-submit, etc.),
# parse_cdp_post would replace the array with [] and wipe stored CDP content.
CDP_JSON_POST_KEYS = (
    ("faculty_json", "faculty"),
    ("weekly_theory_json", "weekly_theory"),
    ("weekly_practical_json", "weekly_practical"),
    ("assessments_theory_json", "assessments_theory"),
    ("assessments_practical_json", "assessments_practical"),
    ("prepared_by_json", "prepared_by"),
)


def restore_cdp_json_arrays_from_snapshot(request, old_data, parsed):
    """
    If a JSON hidden field was not posted (missing or empty string), keep the previous `old_data`
    value for that key. If the browser sent explicit `[]`, it is parsed normally (user cleared rows).
    """
    old_data = old_data or {}
    for post_key, data_key in CDP_JSON_POST_KEYS:
        raw = request.POST.get(post_key)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            if data_key in old_data:
                parsed[data_key] = copy.deepcopy(old_data[data_key])
    return parsed


def apply_catalog_field_lock_to_parsed(old_data, parsed, *, is_superuser):
    """
    For non-superusers, replace catalog-derived keys in `parsed` with values from `old_data`
    so crafted POST data cannot alter catalog content.
    """
    if is_superuser:
        return parsed
    out = {**parsed}
    for k in CATALOG_LOCKED_DOC_DATA_KEYS:
        if k in old_data:
            out[k] = copy.deepcopy(old_data[k])
    return out


def faculty_row_from_staff_profile(profile):
    """Shape matches CDP faculty JSON and Pick Staff population (onStaffSelect)."""
    return {
        "staff": profile.name or "",
        "name": profile.name or "",
        "room_no": (profile.office or "").strip(),
        "office_hours": "",
        "office_extension": (profile.extension or "").strip(),
        "email": (profile.email or "").strip(),
        "schedule": [],
    }


def prepared_by_row_from_staff_profile(profile):
    return {
        "staff_user_id": str(profile.user_id),
        "staff_name": profile.name or "",
        "branch": profile.branch,
        "signature_image": "",
        "submission_date": "",
    }


def is_faculty_unseeded(faculty_list):
    """True when there is no meaningful faculty row yet (seed current user)."""
    if not faculty_list:
        return True
    if len(faculty_list) == 1:
        f = faculty_list[0] or {}
        if (f.get("name") or "").strip():
            return False
        if (f.get("email") or "").strip():
            return False
        if (f.get("staff") or "").strip():
            return False
        return True
    return False


def is_prepared_by_unseeded(prepared_by_list):
    """Legacy helper: prepared_by now lists only *additional* signers (not the owner)."""
    if not prepared_by_list:
        return True
    if len(prepared_by_list) == 1:
        r = prepared_by_list[0] or {}
        if str(r.get("staff_user_id") or "").strip():
            return False
        if (r.get("staff_name") or "").strip():
            return False
        return True
    return False


def seed_cdp_edit_data_for_user(data, user, *, owner_user_id=None):
    """
    Mutates `data` (a copy of doc.data). Inserts current user into faculty when unseeded.
    prepared_by holds only *additional* signers; the owner signs on the edit page (not listed here).
    Strips legacy rows where staff_user_id equals the document owner.
    """
    from apps.accounts.models import StaffProfile

    pb = data.get("prepared_by") or []
    if owner_user_id is not None:
        oid = str(owner_user_id)
        pb = [r for r in pb if str((r or {}).get("staff_user_id") or "") != oid]
        data["prepared_by"] = pb

    try:
        profile = StaffProfile.objects.select_related("user").get(user=user)
    except StaffProfile.DoesNotExist:
        return data
    if is_faculty_unseeded(data.get("faculty")):
        data["faculty"] = [faculty_row_from_staff_profile(profile)]
    return data


def resolve_prepared_by_branches_from_staff(data):
    """
    Overwrite prepared_by[].branch from StaffProfile for each staff_user_id.
    Client-submitted branch text is not trusted (UI is read-only; POST can still be forged).
    """
    from apps.accounts.models import StaffProfile

    rows = data.get("prepared_by")
    if not rows:
        return data
    uids = []
    for r in rows:
        s = str((r or {}).get("staff_user_id") or "").strip()
        if s.isdigit():
            uids.append(int(s))
    profiles = (
        {p.user_id: p for p in StaffProfile.objects.filter(user_id__in=uids)}
        if uids
        else {}
    )
    for r in rows:
        if not isinstance(r, dict):
            continue
        s = str(r.get("staff_user_id") or "").strip()
        if s.isdigit():
            p = profiles.get(int(s))
            r["branch"] = p.branch if p else ""
        else:
            r["branch"] = ""
    return data


def merge_data_with_doc(doc):
    """Ensure doc.data has all keys; merge with defaults."""
    if doc.data is None:
        doc.data = {}
    default = default_cdp_data()
    for k, v in default.items():
        if k not in doc.data:
            doc.data[k] = v
    # Backfill semester_term only when doc.semester is a known term (not the legacy creation-date placeholder).
    if not doc.data.get("semester_term") and doc.semester:
        term_map = {"Fall": "Fall", "Spring": "Spring", "Summer": "Summer", "S1": "Fall", "S2": "Spring", "S3": "Summer"}
        mapped = term_map.get(doc.semester)
        if mapped:
            doc.data["semester_term"] = mapped
    return doc.data
