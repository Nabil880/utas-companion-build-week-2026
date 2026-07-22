from __future__ import annotations
import streamlit as st
import pandas as pd
from pathlib import Path
from core.auth import issue_student_code, verify_student_code, disable_student_code
from core.utils import ensure_dir, sha256_bytes, safe_student_id
from core.storage import Storage
from core.parsing import parse_advisee_report_pdf, parse_transcript_pdf
from core.status import compute_student_status
from core.backup import make_backup_zip, restore_backup_zip
from core.exports import render_counseling_form_docx
from datetime import datetime, date
from io import BytesIO
from PIL import Image
from streamlit_drawable_canvas import st_canvas
import yaml

APP_ROOT = Path(__file__).parent
DATA_DIR = ensure_dir(APP_ROOT / "data")
TEMPLATES_DIR = ensure_dir(APP_ROOT / "templates")

# --- Load config.yaml (app + lecturers) ---
CONFIG_PATH = APP_ROOT / "config.yaml"

try:
    CONFIG = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
except Exception:
    CONFIG = {}

APP_META = CONFIG.get("app", {}) or {}
LECTURERS = CONFIG.get("lecturers", []) or []
ADVISORS = [lec for lec in LECTURERS if lec.get("is_advisor")]

CODE_INDEX = {
    str(lec.get("code", "")).strip().lower(): lec
    for lec in ADVISORS
    if str(lec.get("code", "")).strip()
}

# App name retrieved from conffig.yaml
app_title = APP_META.get("name", "UTAS Academic Advising Companion")
st.set_page_config(page_title=app_title, layout="wide")

store = Storage(DATA_DIR)

def set_busy(k: str, v: bool) -> None:
    st.session_state[k] = v

def busy(k: str) -> bool:
    return bool(st.session_state.get(k, False))
def save_canvas_signature_png(image_data, out_path: Path) -> bytes:
    """
    image_data: numpy-like RGBA array from st_canvas
    writes PNG bytes to out_path and returns the bytes
    """
    img = Image.fromarray(image_data.astype("uint8")).convert("RGBA")
    bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
    bg.alpha_composite(img)
    out = bg.convert("RGB")

    bio = BytesIO()
    out.save(bio, format="PNG")
    b = bio.getvalue()

    ensure_dir(out_path.parent)
    out_path.write_bytes(b)
    return b
# login for advisor
if "advisor" not in st.session_state:
    st.session_state["advisor"] = None

st.sidebar.title("UTAS Advising Companion")

# --- Advisor login using config.yaml codes ---
st.sidebar.subheader("Advisor Login")

current_adv = st.session_state.get("advisor")

if current_adv is None:
    with st.sidebar.form("advisor_login_form"):
        code_in = st.text_input("Advisor code", placeholder="e.g., demo-advisor", key="adv_code")
        login = st.form_submit_button("Login")

    if login:
        key = (code_in or "").strip().lower()
        adv = CODE_INDEX.get(key)
        if not adv:
            st.sidebar.error("Invalid advisor code or not allowed as advisor.")
        else:
            st.session_state["advisor"] = adv
            st.sidebar.success(f"Logged in as {adv.get('name','')} ({adv.get('unit','')})")
            st.rerun()
else:
    st.sidebar.success(f"{current_adv.get('name', '')}")
    st.sidebar.caption(
        f"{current_adv.get('designation','')} · {current_adv.get('unit','')}\n"
        f"{current_adv.get('email','')}"
    )
    if st.sidebar.button("Logout"):
        st.session_state["advisor"] = None
        st.rerun()


def default_academic_year(d: date) -> str:
    # UTAS academic year usually starts around September
    start = d.year if d.month >= 9 else d.year - 1
    return f"{start}-{start+1}"

def default_semester(d: date) -> str:
    if d.month in (6, 7):
        return "Summer"
    return "S1" if d.month >= 8 else "S2"

today = datetime.now().date()

if "ctx_ay" not in st.session_state:
    st.session_state["ctx_ay"] = default_academic_year(today)
if "ctx_sem" not in st.session_state:
    st.session_state["ctx_sem"] = default_semester(today)

st.sidebar.subheader("Term Context")
ay = st.sidebar.text_input("Academic Year", key="ctx_ay")
sem = st.sidebar.selectbox("Semester", ["S1", "S2", "Summer"], key="ctx_sem")

# --- Advisor identity for logs / forms ---
current_adv = st.session_state.get("advisor")

if current_adv is not None:
    advisor_id = current_adv.get("code") or current_adv.get("email") or current_adv.get("name") or "advisor"
    st.sidebar.write(f"Advisor: **{current_adv.get('name','')}**")
    st.sidebar.caption(
        f"Code: {current_adv.get('code','')} · Unit: {current_adv.get('unit','')}"
    )
else:
    # Fallback for dev/testing if not using config.yaml login
    if "ctx_advisor" not in st.session_state:
        st.session_state["ctx_advisor"] = ""
    advisor_id = st.sidebar.text_input(
        "Advisor ID (fallback if not logged in)",
        key="ctx_advisor",
        placeholder="e.g., 12403505",
    )

st.sidebar.divider()


page = st.sidebar.radio("Navigate", [
    "Advisor Dashboard",
    "Import / Upload",
    "Advisee Profile",
    "Advising Sessions",
    "Probation Tracker",
    "Student Portal",
    "Forms",
    "Backup / Restore",
    "Audit Logs",
])



st.sidebar.caption("Local JSON + files (use Backup/Restore on Streamlit Cloud).")

# Import / Upload
if page == "Import / Upload":
    st.header("Import / Upload")
    with st.form("import_form"):
        roster_pdf = st.file_uploader("Advisee Report (PDF)", type=["pdf"])
        transcript_sid = st.text_input("Student ID for transcript upload (e.g., 99J90018)")
        transcript_pdf = st.file_uploader("Transcript PDF (for the student above)", type=["pdf"])
        submit = st.form_submit_button("Import", disabled=busy("busy_import"))

    if submit:
        set_busy("busy_import", True)

        if roster_pdf is not None:
            b = roster_pdf.read()
            up = DATA_DIR / "_uploads" / f"roster_{sha256_bytes(b)[:12]}.pdf"
            up.write_bytes(b)

            roster = parse_advisee_report_pdf(str(up))
            imported = 0
            
            for r in roster:
                sid = safe_student_id(r.get("student_id", ""))
                if not sid:
                    continue
            
                prof_path = store.advisee_profile_path(sid)
                prof = store.read_json(prof_path, default={}) or {"student_id": sid}
            
                prof.update({
                    "student_id": sid,
            
                    # Names
                    "student_name": r.get("student_name_en", "") or prof.get("student_name", ""),
                    "student_name_ar": r.get("student_name_ar", ""),
            
                    # Basics
                    "gender": r.get("gender", ""),
                    "email": r.get("email", ""),
                    "status_code": r.get("status_code", ""),
                    "mobile": r.get("mobile", ""),
                    "level": r.get("level", ""),
            
                    # Totals + GPA columns (these are what your status should use)
                    "sem_total": r.get("sem_total"),
                    "adv_total": r.get("adv_total"),
                    "reg_total": r.get("reg_total"),
                    "sem_gpa": r.get("sem_gpa"),
                    "acu_gpa": r.get("acu_gpa"),
                    "lvl_gpa": r.get("lvl_gpa"),
            
                    # Other
                    "fdl4_mark": r.get("fdl4_mark"),
                    "ielts_mark": r.get("ielts_mark"),
                    "eligibility": r.get("eligibility", ""),
                    "probation": r.get("probation", ""),
            
                    # Keep raw for debugging
                    "last_roster_raw": r.get("raw", ""),
                    #default for UNIT or SPECIALIZATION
                    "dept_blob": r.get("dept_blob", ""),

                })
            
                store.write_json(prof_path, prof)
                imported += 1


            store.log_event(actor=advisor_id.strip() or "advisor", action="import_roster_pdf", meta={"imported": imported})
            st.success(f"Imported/updated {imported} advisee profiles (MVP mapping).")

        if transcript_pdf is not None and transcript_sid.strip():
            sid = safe_student_id(transcript_sid)
            docs = store.advisee_docs_dir(sid)
            b = transcript_pdf.read()
            up = DATA_DIR / "_uploads" / f"transcript_{sid}_{sha256_bytes(b)[:12]}.pdf"
            up.write_bytes(b)
            (docs / "transcript_latest.pdf").write_bytes(b)

            parsed = parse_transcript_pdf(up)
            store.write_json(store.advisee_transcript_path(sid), parsed)
            store.log_event(actor=advisor_id.strip() or "advisor", action="import_transcript_pdf", student_id=sid, meta={"courses": len(parsed.get("courses", []))})
            st.success(f"Imported transcript for {sid}. Parsed courses: {len(parsed.get('courses', []))}")

        set_busy("busy_import", False)

# Dashboard
elif page == "Advisor Dashboard":
    st.header("Advisor Dashboard")
    profiles = []
    for p in (DATA_DIR / "advisees").glob("*/profile.json"):
        profiles.append(store.read_json(p, default={}) or {})

    if not profiles:
        st.info("No advisees yet. Go to Import / Upload.")
    else:
        df = pd.DataFrame(profiles).fillna("")
        q = st.text_input("Search")
        if q:
            ql = q.lower()
            df = df[df.apply(lambda row: ql in " ".join(map(str, row.values)).lower(), axis=1)]

        colors, reasons = [], []
        for _, row in df.iterrows():
            c, r = compute_student_status(row.to_dict())
            colors.append(c)
            reasons.append("; ".join(r))
        df["status_color"] = colors
        df["status_reasons"] = reasons

        BG = {
            "red":   "#ffe6e6",
            "amber": "#fff3cd",
            "yellow":"#fff9c4",
            "green": "#e6ffed",
            "blue":  "#e7f1ff",
            "gray":  "#f2f2f2",
        }
        
        def _highlight_row(s):
            bg = BG.get(str(s.get("status_color", "")).strip(), "")
            if not bg:
                # still force readable text in case theme sets it odd
                return ["color: #111; font-weight: 600;"] * len(s)
        
            style = f"""
                background-color: {bg};
                color: #111;
                font-weight: 600;
                border-bottom: 1px solid #ddd;
            """
            return [style] * len(s)

        
        order = {"red": 0, "amber": 1, "yellow": 2, "green": 3, "blue": 4, "gray": 5}
        df["__ord"] = df["status_color"].map(lambda c: order.get(c, 99))
        df = df.sort_values(["__ord", "student_id"]).drop(columns=["__ord"])
        
        view = df[["student_id", "student_name", "status_color", "status_reasons"]]

        def _status_badge(val):
            v = str(val).strip()
            bg = BG.get(v, "#f2f2f2")
            return f"background-color: {bg}; color: #111; font-weight: 800;"
        
        styled = (
            view.style
            .apply(_highlight_row, axis=1)
            .map(_status_badge, subset=["status_color"])
        )
        
        st.dataframe(styled, width="stretch", hide_index=True)



# Profile
elif page == "Advisee Profile":
    st.header("Advisee Profile")
    sid = safe_student_id(st.text_input("Student ID"))
    if not sid:
        st.info("Enter a student ID.")
    else:
        prof = store.read_json(store.advisee_profile_path(sid), default=None)
        if not prof:
            st.error("No profile found. Import roster first.")
        else:
            c, rs = compute_student_status(prof)
            st.subheader(f"{prof.get('student_name','(name pending mapping)')} — {sid}")
            st.caption(f"Status: {c} | " + " | ".join(rs))
            col1, col2 = st.columns(2)
            with col1:
                st.write("### Profile")
                st.json(prof)
            with col2:
                st.write("### Transcript")
                tr = store.read_json(store.advisee_transcript_path(sid), default={}) or {}
                st.json(tr.get("summary", {}))
                if tr.get("courses"):
                    st.dataframe(pd.DataFrame(tr["courses"]).head(100), width="stretch")
# Advising sessions page
elif page == "Advising Sessions":
    st.header(f"Advising Sessions — {ay} / {sem}")

    # Load profiles for selection
    profiles = []
    for p in (DATA_DIR / "advisees").glob("*/profile.json"):
        profiles.append(store.read_json(p, default={}) or {})

    if not profiles:
        st.info("No advisees yet. Go to Import / Upload.")
    else:
        dfp = pd.DataFrame(profiles).fillna("")
        id2name = {r["student_id"]: r.get("student_name", "") for _, r in dfp.iterrows() if r.get("student_id")}

        search = st.text_input("Search advisee (name or ID)")
        ids = sorted(id2name.keys())

        if search:
            s = search.lower().strip()
            ids = [sid for sid in ids if s in sid.lower() or s in (id2name.get(sid, "").lower())]

        sid = st.selectbox(
            "Select advisee",
            options=ids,
            format_func=lambda x: f"{x} — {id2name.get(x, '')}",
        )

        prof = store.read_json(store.advisee_profile_path(sid), default={}) or {}
        color, rs = compute_student_status(prof)

        st.caption(f"Status: {color} | " + " | ".join(rs))

        sess_path = store.advising_session_path(ay, sem, sid)
        sess = store.read_json(sess_path, default={}) or {}
        st.divider()
        st.subheader("Signatures")

        adv_sig_path = store.signature_png_path(sid, ay, sem, kind="undertaking_advisor")
        adv_meta_path = store.signature_meta_path(sid, ay, sem, kind="undertaking_advisor")

        if adv_sig_path.exists():
            st.image(adv_sig_path.read_bytes(), caption="Saved advisor signature", width=320)

        ver_key = f"adv_sig_ver_{sid}_{ay}_{sem}"
        if ver_key not in st.session_state:
            st.session_state[ver_key] = 0

        canvas_key = f"adv_sig_canvas_{sid}_{ay}_{sem}_{st.session_state[ver_key]}"
        canvas = st_canvas(
            height=180,
            width=520,
            stroke_width=2,
            stroke_color="#000000",
            background_color="#FFFFFF",
            drawing_mode="freedraw",
            key=canvas_key,
        )

        c1, c2 = st.columns(2)
        if c1.button("Clear advisor signature canvas"):
            st.session_state[ver_key] += 1
            st.rerun()

        if c2.button("Save advisor signature"):
            if canvas.image_data is None:
                st.error("No signature detected.")
            else:
                b = save_canvas_signature_png(canvas.image_data, adv_sig_path)
                adv = st.session_state.get("advisor") or {}
                meta = {
                    "student_id": sid,
                    "academic_year": ay,
                    "semester": sem,
                    "kind": "undertaking_advisor",
                    "bytes": len(b),
                    "sha256_12": sha256_bytes(b)[:12],
                    "saved_at": datetime.now().isoformat(timespec="seconds"),
                    # multi-user sign-off fields
                    "advisor_code": advisor_id.strip() or "advisor",
                    "advisor_name": adv.get("name", ""),
                    "advisor_unit": adv.get("unit", ""),
                    "advisor_email": adv.get("email", ""),
                    "actor": advisor_id.strip() or "advisor",
                }
                store.write_json(adv_meta_path, meta)
                store.log_event(
                    actor=advisor_id.strip() or "advisor",
                    action="save_signature_advisor",
                    student_id=sid,
                    meta={"academic_year": ay, "semester": sem},
                )
                st.success("Advisor signature saved.")

        # Defaults
        dflt_date = sess.get("meeting_date")
        dflt_date = datetime.fromisoformat(dflt_date).date() if dflt_date else datetime.now().date()

        with st.form("session_form"):
            from datetime import time

            # defaults
            def _parse_hhmm(s: str):
                try:
                    hh, mm = s.split(":")
                    return time(int(hh), int(mm))
                except Exception:
                    return time(0, 0)
            
            dflt_start = _parse_hhmm(sess.get("start_time", ""))
            dflt_end   = _parse_hhmm(sess.get("end_time", ""))
            
            adv = st.session_state.get("advisor") or {}
            default_unit = sess.get("unit") or adv.get("unit") or prof.get("dept_blob", "")
            unit = st.text_input("UNIT (auto)", value=default_unit)

            spec = st.text_input("SPECIALIZATION (auto)", value=sess.get("specialization") or "")
            
            start_t = st.time_input("Start of meeting time", value=dflt_start)
            end_t   = st.time_input("End of meeting time", value=dflt_end)
            
            topics = st.multiselect(
                "Topics discussed",
                ["Degree audit", "Academic performance", "Timetable issues", "Registration issues", "Course"],
                default=sess.get("topics", []),
            )
            
            next_date = st.date_input("Next meeting date", value=datetime.now().date())
            next_time = st.time_input("Next meeting time", value=time(0, 0))

            meeting_date = st.date_input("Meeting date", value=dflt_date)
            mode = st.selectbox("Mode", ["In-person", "Online (MS Teams)", "Email"], index=0)
            summary = st.text_area("Summary / discussion notes", value=sess.get("summary", ""), height=140)
            risks = st.text_area("Risks / issues (why at risk?)", value=sess.get("risks", ""), height=100)
            actions = st.text_area("Action items (advisor + student)", value=sess.get("actions", ""), height=120)

            plan_raw = st.text_area(
                "Proposed plan (course codes, one per line or comma-separated)",
                value=sess.get("plan_raw", ""),
                height=90,
            )

            undertaking_required = st.checkbox("Undertaking required", value=bool(sess.get("undertaking_required", False)))
            student_ack = st.checkbox("Student acknowledged plan", value=bool(sess.get("student_ack", False)))

            colA, colB = st.columns(2)
            with colA:
                save = st.form_submit_button("Save session", disabled=busy("busy_session"))
            with colB:
                gen = st.form_submit_button("Save + Generate Counseling Form", disabled=busy("busy_session"))


        if save or gen:
            set_busy("busy_session", True)
        
            plan_list = [x.strip().upper() for x in plan_raw.replace(",", "\n").splitlines() if x.strip()]
            
            adv = st.session_state.get("advisor") or {}
            payload = {
                "academic_year": ay,
                "semester": sem,
                "advisor_id": advisor_id.strip() or "advisor",
                "advisor_name": adv.get("name", ""),
                "advisor_unit": adv.get("unit", ""),
                "advisor_email": adv.get("email", ""),
                "student_id": sid,
                "student_name": prof.get("student_name", ""),
                "status_color": color,
                "status_reasons": rs,
            
                "meeting_date": meeting_date.isoformat(),
                "mode": mode,
                "summary": summary,
                "risks": risks,
                "actions": actions,
                "plan_raw": plan_raw,
                "plan_courses": plan_list,
                "undertaking_required": undertaking_required,
                "student_ack": student_ack,
            
                # NEW fields
                "unit": unit,
                "specialization": spec,
                "start_time": start_t.strftime("%H:%M"),
                "end_time": end_t.strftime("%H:%M"),
                "topics": topics,
                "next_meeting": f"{next_date.isoformat()} {next_time.strftime('%H:%M')}",
            
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }

        
            store.write_json(sess_path, payload)
            store.log_event(
                actor=advisor_id.strip() or "advisor",
                action="save_advising_session",
                student_id=sid,
                meta={"academic_year": ay, "semester": sem},
            )
        
            st.success(f"Saved: {sess_path.name}")
        
            if gen:
                template = TEMPLATES_DIR / "Student Advisor Counseling Form.docx"
                if not template.exists():
                    st.error("Template missing: templates/Student Advisor Counseling Form.docx")
                else:
                    meeting_details = (
                        f"{summary}\n\n"
                        f"Risks / issues:\n{risks}\n\n"
                        f"Proposed plan:\n" + (", ".join(plan_list) if plan_list else "")
                    ).strip()
                    
                    adv = st.session_state.get("advisor") or {}
                    advisor_label = adv.get("name") or advisor_id.strip() or "Advisor"
                    unit_for_form = unit  # or adv.get("unit", unit)
                    fields = {
                        "NAME": prof.get("student_name", ""),
                        "UNIT": unit_for_form,
                        "ID": sid,
                        "SPECIALIZATION": spec,
                        "ADVISOR": advisor_label,
                        "LEVEL": prof.get("level", ""),
                        "SEMESTER": f"{ay} / {sem}",
                        "STUDENT_MOBILE": prof.get("mobile", ""),
                        "MEETING_DATE": meeting_date.strftime("%Y/%m/%d"),
                        "MODE": mode,
                        "START_TIME": start_t.strftime("%H:%M"),
                        "END_TIME": end_t.strftime("%H:%M"),
                        "TOPICS": topics,
                        "MEETING_DETAILS": meeting_details,
                        "ACTIONS": actions,
                        "NEXT_MEETING": f"{next_date.strftime('%Y/%m/%d')} {next_time.strftime('%H:%M')}",
                    }
        
                    out_dir = store.advisee_docs_dir(sid)
                    out_path = out_dir / f"Counseling_Form_{sid}_{ay}_{sem}_{meeting_date.isoformat()}.docx"
                    stu_sig = store.signature_png_path(sid, ay, sem, "undertaking_student")
                    adv_sig = store.signature_png_path(sid, ay, sem, "undertaking_advisor")

                    if stu_sig.exists():
                        fields["STUDENT_SIGNATURE_PATH"] = str(stu_sig)
                    if adv_sig.exists():
                        fields["ADVISOR_SIGNATURE_PATH"] = str(adv_sig)

                    # Returns a dict with info about signature placeholders/embedding
                    sig_info = render_counseling_form_docx(template, out_path, fields) or {}

                    # Helpful warnings if we *expected* signatures to be embedded
                    if (fields.get("ADVISOR_SIGNATURE_PATH") or fields.get("STUDENT_SIGNATURE_PATH")):
                        if not (sig_info.get("embedded_advisor") or sig_info.get("embedded_student")):
                            st.warning(
                                "Signatures were not embedded. "
                                "Most likely the placeholders are inside a TextBox/Shape in Word, "
                                "or the placeholders {{ADVISOR_SIGNATURE}} / {{STUDENT_SIGNATURE}} "
                                "are missing from the main body/header/footer."
                            )
                            st.json(sig_info)

                    store.log_event(
                        actor=advisor_id.strip() or "advisor",
                        action="generate_counseling_form",
                        student_id=sid,
                    )

                    if out_path.exists():
                        st.download_button(
                            "Download counseling form",
                            data=out_path.read_bytes(),
                            file_name=out_path.name,
                        )
                        st.caption("This file is also saved under the student's documents folder for future reference.")
                    else:
                        st.error(
                            "The counseling form file was not created. "
                            "Please double-check the template and try again."
                        )

        

        
            set_busy("busy_session", False)


        if sess:
            st.divider()
            st.write("### Current saved session JSON")
            st.json(store.read_json(sess_path, default={}) or {})

#probation tracker
elif page == "Probation Tracker":
    st.header(f"Probation / Progress Tracker — {ay} / {sem}")

    # Load profiles for selection
    profiles = []
    for p in (DATA_DIR / "advisees").glob("*/profile.json"):
        profiles.append(store.read_json(p, default={}) or {})

    if not profiles:
        st.info("No advisees yet. Go to Import / Upload.")
    else:
        dfp = pd.DataFrame(profiles).fillna("")
        id2name = {r["student_id"]: r.get("student_name", "") for _, r in dfp.iterrows() if r.get("student_id")}

        search = st.text_input("Search advisee (name or ID)", key="pt_search")
        ids = sorted(id2name.keys())
        if search:
            s = search.lower().strip()
            ids = [x for x in ids if s in x.lower() or s in (id2name.get(x, "").lower())]

        sid = st.selectbox(
            "Select advisee",
            options=ids,
            format_func=lambda x: f"{x} — {id2name.get(x, '')}",
            key="pt_sid",
        )

        prof = store.read_json(store.advisee_profile_path(sid), default={}) or {}
        color, rs = compute_student_status(prof)
        st.caption(f"{prof.get('student_name','')} — Status: {color} | " + " | ".join(rs))

        # Term-aware tracker + session
        trk_path = store.progress_tracker_path(sid, ay, sem)
        trk = store.read_json(trk_path, default={}) or {}

        sess_path = store.advising_session_path(ay, sem, sid)
        sess = store.read_json(sess_path, default={}) or {}

        # Evidence snapshot
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Session saved?", "Yes" if bool(sess) else "No")
        col2.metric("Student updated tracker?", "Yes" if bool(trk.get("student_updated_at")) else "No")
        col3.metric("Student acknowledged plan?", "Yes" if bool(trk.get("student_ack")) else "No")
        col4.metric("Attachments", str(len(trk.get("attachments", []) or [])))

        st.divider()

        # ---------- View student inputs (read-only) ----------
        st.subheader("Student inputs (read-only)")

        def _v(k: str) -> str:
            v = trk.get(k, "")
            return "" if v is None else str(v)

        view_df = pd.DataFrame([
            ["Quiz 1", _v("quiz1_expected"), _v("quiz1_actual")],
            ["Quiz 2", _v("quiz2_expected"), _v("quiz2_actual")],
            ["Quiz 3", _v("quiz3_expected"), _v("quiz3_actual")],
            ["Midterm", _v("midterm_expected"), _v("midterm_actual")],
            ["Final", _v("final_expected"), _v("final_actual")],
        ], columns=["Assessment", "Expected", "Actual"])
        st.dataframe(view_df, width="stretch", hide_index=True)

        st.write(f"**Overall status (student):** {_v('overall_status') or '—'}")
        st.write(f"**Key updates:** {_v('key_updates') or '—'}")
        st.write(f"**Blockers:** {_v('blockers') or '—'}")
        st.write(f"**Support needed:** {_v('support_needed') or '—'}")
        st.write(f"**Student ack:** {'Yes' if bool(trk.get('student_ack')) else 'No'}")
        st.write(f"**Student updated at:** {_v('student_updated_at') or '—'}")

        # ---------- Attachments ----------
        st.subheader("Attachments")
        attachments = trk.get("attachments", []) or []
        term_dir = store.progress_tracker_term_dir(sid, ay, sem)
        att_dir = term_dir / "attachments"

        if not attachments:
            st.info("No attachments uploaded by student.")
        else:
            for i, a in enumerate(attachments):
                orig = a.get("original_name", "attachment")
                saved_as = a.get("saved_as", "")
                p = att_dir / saved_as if saved_as else None
                cols = st.columns([3, 2, 2])
                cols[0].write(f"**{orig}**")
                cols[1].write(f"{a.get('bytes', '')} bytes")
                cols[2].write(f"hash: {a.get('sha256_12','')}")
                if p and p.exists():
                    st.download_button(
                        label=f"Download: {orig}",
                        data=p.read_bytes(),
                        file_name=orig,
                        key=f"pt_dl_{i}",
                    )
                else:
                    st.warning(f"Missing file on disk: {saved_as}")

        st.divider()

        # ---------- Advisor review + comment (write) ----------
        st.subheader("Advisor review (write)")

        advisor_existing_comment = str(trk.get("advisor_comment", "") or "")
        advisor_reviewed = bool(trk.get("advisor_reviewed", False))

        with st.form("advisor_review_form"):
            advisor_comment = st.text_area(
                "Advisor comment / guidance",
                value=advisor_existing_comment,
                height=160,
            )

            advisor_flag = st.selectbox(
                "Advisor risk flag",
                ["", "On track", "At risk", "High risk (probation focus)"],
                index=["", "On track", "At risk", "High risk (probation focus)"].index(trk.get("advisor_flag", "") or ""),
            )

            followup_required = st.checkbox(
                "Follow-up meeting required",
                value=bool(trk.get("followup_required", False)),
            )

            reviewed_now = st.checkbox(
                "Mark as reviewed (evidence complete for this term)",
                value=advisor_reviewed,
            )

            save_review = st.form_submit_button("Save advisor review", disabled=busy("busy_tracker_review"))

        if save_review:
            set_busy("busy_tracker_review", True)

            merged = dict(trk) if isinstance(trk, dict) else {}
            merged.update({
                "academic_year": ay,
                "semester": sem,
                "student_id": sid,
                "student_name": prof.get("student_name", ""),

                # Advisor-only fields
                "advisor_id": advisor_id.strip() or "advisor",
                "advisor_comment": advisor_comment.strip(),
                "advisor_flag": advisor_flag,
                "followup_required": bool(followup_required),
                "advisor_reviewed": bool(reviewed_now),
                "advisor_updated_at": datetime.now().isoformat(timespec="seconds"),
            })

            # If first time marking reviewed, stamp it
            if reviewed_now and not merged.get("advisor_reviewed_at"):
                merged["advisor_reviewed_at"] = datetime.now().isoformat(timespec="seconds")

            store.write_json(trk_path, merged)
            store.log_event(
                actor=advisor_id.strip() or "advisor",
                action="advisor_review_progress_tracker",
                student_id=sid,
                meta={"academic_year": ay, "semester": sem, "reviewed": bool(reviewed_now)},
            )
            st.success("Advisor review saved.")
            set_busy("busy_tracker_review", False)

        # Optional debug
        if trk_path.exists():
            st.divider()
            st.write("### Current tracker JSON (advisor view)")
            st.json(store.read_json(trk_path, default={}) or {})


# Student Portal (code-based login) — student can update ONLY their tracker + acknowledge plan
elif page == "Student Portal":
    st.header("Student Portal")

    # ---------------- Advisor: issue/reset codes ----------------
    with st.expander("Advisor: Issue / Reset student access code", expanded=False):
        sid_issue = safe_student_id(st.text_input("Student ID (to issue code for)", key="sp_issue_sid"))
        col1, col2, col3 = st.columns([1, 1, 2])
        with col1:
            ttl_days = st.number_input("TTL days", min_value=7, max_value=365, value=120, step=1, key="sp_ttl")
        with col2:
            do_issue = st.button("Issue / Reset code", key="sp_issue_btn")
        with col3:
            do_disable = st.button("Disable code", key="sp_disable_btn")

        if do_issue:
            if not sid_issue:
                st.error("Enter a valid Student ID.")
            else:
                code = issue_student_code(store, sid_issue, ttl_days=int(ttl_days), actor=advisor_id.strip() or "advisor")
                st.success("Code issued. Share this code securely with the student (shown only now):")
                st.code(code)

        if do_disable:
            if not sid_issue:
                st.error("Enter a valid Student ID.")
            else:
                ok = disable_student_code(store, sid_issue, actor=advisor_id.strip() or "advisor")
                st.success("Code disabled.") if ok else st.warning("No code found for this student.")

    st.divider()

    # ---------------- Student login ----------------
    if "student_authed" not in st.session_state:
        st.session_state["student_authed"] = False
    if "student_sid" not in st.session_state:
        st.session_state["student_sid"] = ""

    if not st.session_state["student_authed"]:
        st.subheader("Login")
        with st.form("student_login_form"):
            sid_in = st.text_input("Student ID", key="sp_login_sid")
            code_in = st.text_input("Access code", type="password", key="sp_login_code")
            login = st.form_submit_button("Login")

        if login:
            sid_norm = safe_student_id(sid_in)
            ok, msg = verify_student_code(store, sid_norm, code_in)
            if ok:
                st.session_state["student_authed"] = True
                st.session_state["student_sid"] = sid_norm
                st.success("Logged in.")
            else:
                st.error(msg)

    else:
        sid = st.session_state["student_sid"]
        colA, colB = st.columns([1, 1])
        with colA:
            st.success(f"Logged in as: {sid}")
        with colB:
            if st.button("Logout"):
                st.session_state["student_authed"] = False
                st.session_state["student_sid"] = ""
                st.rerun()

        prof = store.read_json(store.advisee_profile_path(sid), default={}) or {}
        color, rs = compute_student_status(prof)
        st.caption(f"{prof.get('student_name','')} — Status: {color} | " + " | ".join(rs))

        # ---------------- Show proposed plan from Advising Session (if exists) ----------------
        sess_path = store.advising_session_path(ay, sem, sid)
        sess = store.read_json(sess_path, default={}) or {}
        st.subheader(f"Proposed Plan — {ay} / {sem}")

        if sess:
            plan_courses = sess.get("plan_courses") or []
            next_meeting = sess.get("next_meeting") or ""
            st.write("**Courses:**")
            st.write(", ".join(plan_courses) if plan_courses else "—")
            st.write(f"**Next meeting:** {next_meeting or '—'}")
            st.write("**Summary:**")
            st.write(sess.get("summary") or "—")
        else:
            st.info("No advising session has been saved for this term yet. Ask your advisor to create it.")

        # ---------------- Student updates tracker (term-aware) ----------------
        st.subheader(f"Progress Tracker — {ay} / {sem}")

        trk_path = store.progress_tracker_path(sid, ay, sem)
        trk = store.read_json(trk_path, default={}) or {}

        def _s(k: str) -> str:
            v = trk.get(k, "")
            return "" if v is None else str(v)

        def _bool(k: str) -> bool:
            return bool(trk.get(k, False))

        with st.form("student_tracker_form"):
            st.write("Update your expected/actual marks and progress notes.")

            # Student-editable fields ONLY
            q1e = st.text_input("Quiz 1 Expected", value=_s("quiz1_expected"))
            q1a = st.text_input("Quiz 1 Actual", value=_s("quiz1_actual"))
            q2e = st.text_input("Quiz 2 Expected", value=_s("quiz2_expected"))
            q2a = st.text_input("Quiz 2 Actual", value=_s("quiz2_actual"))
            q3e = st.text_input("Quiz 3 Expected", value=_s("quiz3_expected"))
            q3a = st.text_input("Quiz 3 Actual", value=_s("quiz3_actual"))
            mide = st.text_input("Midterm Expected", value=_s("midterm_expected"))
            mida = st.text_input("Midterm Actual", value=_s("midterm_actual"))
            fine = st.text_input("Final Expected", value=_s("final_expected"))
            fina = st.text_input("Final Actual", value=_s("final_actual"))

            overall_status = st.selectbox(
                "Overall Status",
                ["On track", "At risk"],
                index=0 if (_s("overall_status") or "On track") == "On track" else 1,
            )
            key_updates = st.text_area("Key Updates", value=_s("key_updates"), height=120)
            blockers = st.selectbox("Is there anything blocking your progress?", ["No", "Yes"], index=0 if (_s("blockers") or "No") == "No" else 1)
            support = st.selectbox("Do you need additional support?", ["No", "Yes"], index=0 if (_s("support_needed") or "No") == "No" else 1)

            # Acknowledge the plan (student)
            student_ack = st.checkbox("I acknowledge the proposed plan above", value=_bool("student_ack"))

            uploads = st.file_uploader(
                "Attachments (optional)",
                type=["pdf", "png", "jpg", "jpeg"],
                accept_multiple_files=True,
                key="sp_student_attachments",
            )

            save_student = st.form_submit_button("Save my updates", disabled=busy("busy_student_save"))

        if save_student:
            set_busy("busy_student_save", True)

            # Save attachments
            attachments_meta = trk.get("attachments", []) if isinstance(trk.get("attachments", []), list) else []
            if uploads:
                term_dir = store.progress_tracker_term_dir(sid, ay, sem)
                att_dir = ensure_dir(term_dir / "attachments")
                for f in uploads:
                    b = f.read()
                    h = sha256_bytes(b)[:12]
                    safe_name = f.name.replace("/", "_").replace("\\", "_")
                    out_name = f"{h}_{safe_name}"
                    (att_dir / out_name).write_bytes(b)
                    attachments_meta.append({
                        "original_name": f.name,
                        "saved_as": out_name,
                        "sha256_12": h,
                        "bytes": len(b),
                    })

            # Merge: keep advisor fields intact (advisor_comment, status fields, etc.)
            merged = dict(trk) if isinstance(trk, dict) else {}

            merged.update({
                "academic_year": ay,
                "semester": sem,
                "student_id": sid,
                "student_name": prof.get("student_name", ""),

                "quiz1_expected": q1e, "quiz1_actual": q1a,
                "quiz2_expected": q2e, "quiz2_actual": q2a,
                "quiz3_expected": q3e, "quiz3_actual": q3a,
                "midterm_expected": mide, "midterm_actual": mida,
                "final_expected": fine, "final_actual": fina,

                "overall_status": overall_status,
                "key_updates": key_updates,
                "blockers": blockers,
                "support_needed": support,

                "student_ack": bool(student_ack),
                "student_updated_at": datetime.now().isoformat(timespec="seconds"),
                "attachments": attachments_meta,
            })

            # set first-time acknowledgement timestamp
            if student_ack and not merged.get("student_ack_at"):
                merged["student_ack_at"] = datetime.now().isoformat(timespec="seconds")

            store.write_json(trk_path, merged)
            store.log_event(actor=f"student:{sid}", action="student_update_progress_tracker", student_id=sid, meta={"academic_year": ay, "semester": sem})

            # Optional: also mark student_ack in the advising session file (if it exists)
            if student_ack and sess:
                sess2 = dict(sess)
                sess2["student_ack"] = True
                if not sess2.get("student_ack_at"):
                    sess2["student_ack_at"] = datetime.now().isoformat(timespec="seconds")
                store.write_json(sess_path, sess2)
                store.log_event(actor=f"student:{sid}", action="student_ack_session", student_id=sid, meta={"academic_year": ay, "semester": sem})

            st.success("Saved.")
            set_busy("busy_student_save", False)

        st.divider()
        st.subheader(f"Signature — {ay} / {sem}")

        stu_sig_path = store.signature_png_path(sid, ay, sem, kind="undertaking_student")
        stu_meta_path = store.signature_meta_path(sid, ay, sem, kind="undertaking_student")

        if stu_sig_path.exists():
            st.image(stu_sig_path.read_bytes(), caption="Your saved signature", width=320)

        ver_key = f"stu_sig_ver_{sid}_{ay}_{sem}"
        if ver_key not in st.session_state:
            st.session_state[ver_key] = 0

        canvas_key = f"stu_sig_canvas_{sid}_{ay}_{sem}_{st.session_state[ver_key]}"
        canvas = st_canvas(
            height=180,
            width=520,
            stroke_width=2,
            stroke_color="#000000",
            background_color="#FFFFFF",
            drawing_mode="freedraw",
            key=canvas_key,
        )

        c1, c2 = st.columns(2)
        if c1.button("Clear my signature canvas"):
            st.session_state[ver_key] += 1
            st.rerun()

        if c2.button("Save my signature"):
            if canvas.image_data is None:
                st.error("No signature detected.")
            else:
                b = save_canvas_signature_png(canvas.image_data, stu_sig_path)
                meta = {
                    "student_id": sid,
                    "academic_year": ay,
                    "semester": sem,
                    "kind": "undertaking_student",
                    "bytes": len(b),
                    "sha256_12": sha256_bytes(b)[:12],
                    "saved_at": datetime.now().isoformat(timespec="seconds"),
                    "actor": f"student:{sid}",
                }
                store.write_json(stu_meta_path, meta)

                # Optional evidence stamp into tracker
                merged = dict(trk) if isinstance(trk, dict) else {}
                merged["student_signature_saved_at"] = meta["saved_at"]
                store.write_json(trk_path, merged)

                store.log_event(actor=f"student:{sid}", action="save_signature_student", student_id=sid, meta={"academic_year": ay, "semester": sem})
                st.success("Signature saved.")


        # Debug view (optional)
        if trk_path.exists():
            st.divider()
            st.write("### Current tracker JSON (student view)")
            st.json(store.read_json(trk_path, default={}) or {})


# Forms
elif page == "Forms":
    st.header("Forms (Counseling Form MVP)")
    template = TEMPLATES_DIR / "Student Advisor Counseling Form.docx"
    if not template.exists():
        st.error("Template missing: templates/Student Advisor Counseling Form.docx")
    else:
        sid = safe_student_id(st.text_input("Student ID (output saved under their documents)"))
        st.caption("If you add placeholders like {{NAME}} into the DOCX, they will be auto-filled.")
        with st.form("form_gen"):
            name = st.text_input("NAME")
            unit = st.text_input("UNIT")
            advisor = st.text_input("ADVISOR")
            level = st.text_input("LEVEL")
            semester = st.text_input("SEMESTER")
            student_mobile = st.text_input("STUDENT MOBILE")
            submit = st.form_submit_button("Generate DOCX", disabled=busy("busy_form"))

        if submit:
            set_busy("busy_form", True)
            fields = {
                "NAME": name,
                "UNIT": unit,
                "ADVISOR": advisor,
                "LEVEL": level,
                "SEMESTER": semester,
                "ID": sid,
                "STUDENT_MOBILE": student_mobile,
            }
            out_dir = store.advisee_docs_dir(sid) if sid else ensure_dir(DATA_DIR / "_exports")
            out_path = out_dir / f"Counseling_Form_{sid or 'student'}.docx"
            render_counseling_form_docx(template, out_path, fields)
            store.log_event(actor=advisor_id.strip() or "advisor", action="generate_counseling_form", student_id=sid or None)
            st.success("Generated.")
            st.download_button("Download counseling form", data=out_path.read_bytes(), file_name=out_path.name)
            set_busy("busy_form", False)

# Backup/Restore
elif page == "Backup / Restore":
    st.header("Backup / Restore (recommended for Streamlit Cloud)")
    st.write("### Backup")
    with st.form("backup_form"):
        submit_b = st.form_submit_button("Create backup ZIP", disabled=busy("busy_backup"))
    if submit_b:
        set_busy("busy_backup", True)
        zip_bytes = make_backup_zip(DATA_DIR)
        store.log_event(actor=advisor_id.strip() or "advisor", action="backup_created", meta={"bytes": len(zip_bytes)})
        st.download_button("Download backup", data=zip_bytes, file_name="utas_aac_data_backup.zip")
        set_busy("busy_backup", False)

    st.divider()
    st.write("### Restore")
    st.warning("Restoring will replace current `data/`.")
    restore_zip = st.file_uploader("Upload a backup ZIP", type=["zip"])
    confirm = st.text_input("Type RESTORE to confirm")
    with st.form("restore_form"):
        do_restore = st.form_submit_button(
            "Restore now",
            disabled=busy("busy_restore") or restore_zip is None or confirm.strip() != "RESTORE"
        )
    if do_restore:
        set_busy("busy_restore", True)
        ok, msg = restore_backup_zip(DATA_DIR, restore_zip.read())
        store.log_event(actor=advisor_id.strip() or "advisor", action="restore_attempt", meta={"ok": ok, "msg": msg})
        st.success(msg) if ok else st.error(msg)
        set_busy("busy_restore", False)

# Audit
elif page == "Audit Logs":
    st.header("Audit Logs")
    logs = store.read_json(store.audit_path, default=[]) or []
    if not logs:
        st.info("No logs yet.")
    else:
        st.dataframe(pd.DataFrame(list(reversed(logs))).head(300), width="stretch")
