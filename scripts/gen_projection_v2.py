"""One-off generator: builds projection_engine_v2.py from projection_rules_engine.py"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
src_path = ROOT / "apps/advising/projection_rules_engine.py"
src = src_path.read_text(encoding="utf-8")

m = re.search(r"^def generate_rules_first_projection\(", src, re.M)
if not m:
    raise SystemExit("start not found")
start = m.start()

m2 = re.search(
    r"\n    result\[\"candidate_summary\"\] = cs\n    return result\n",
    src[start:],
)
if not m2:
    raise SystemExit("function end not found")
fn = src[start : start + m2.end()]

replacements = [
    ("elective_bucket_key(", "elective_bucket_key_v2("),
    ("is_required_curriculum_row(", "is_required_curriculum_row_v2("),
    ("remaining_obligation_count(", "remaining_obligation_count_v2("),
    ("build_semester_stage_context(", "build_semester_stage_context_v2("),
    ("bucket_rows_for_level(", "bucket_rows_for_level_v2("),
    ("_elective_slot_plan_summary(", "_elective_slot_plan_summary_v2("),
    ("unconsumed_buckets(", "unconsumed_buckets_v2("),
]
for a, b in replacements:
    fn = fn.replace(a, b)

fn = fn.replace("sorted(level_rows, key=row_sort_key)", "sorted(level_rows, key=row_sort_key_v2)")
fn = fn.replace("sorted(next_level_rows, key=row_sort_key)", "sorted(next_level_rows, key=row_sort_key_v2)")
fn = fn.replace("sorted(level_audit, key=row_sort_key)", "sorted(level_audit, key=row_sort_key_v2)")
# sorted_audit rows
fn = re.sub(r"for pc in sorted\((\w+), key=row_sort_key\)", r"for pc in sorted(\1, key=row_sort_key_v2)", fn)

while "elective_bucket_key_v2_v2" in fn:
    fn = fn.replace("elective_bucket_key_v2_v2", "elective_bucket_key_v2")
while "remaining_obligation_count_v2_v2" in fn:
    fn = fn.replace("remaining_obligation_count_v2_v2", "remaining_obligation_count_v2")

header = Path(__file__).parent.joinpath("_projection_v2_header.py.txt").read_text(encoding="utf-8")

fn = fn.replace("def generate_rules_first_projection(", "def generate_projection_engine_v2(", 1)
fn = fn.replace('meta_stamp="rules_v2"', 'meta_stamp="engine_v2"')
fn = fn.replace('"source": "rules_engine_v2"', '"source": "projection_engine_v2"')

old_predicted = '''        predicted_row = {
            "course_code": code,
            "course_title": co.title,
            "curriculum_level": pc.level_bucket,
            "recommended_semester": pc.recommended_semester or "",
            "recommendation_priority": len(included) + 1,
            "recommendation_category": "rules_first_v2",
            "prerequisite_status": "satisfied_with_exception" if same_sem_used else "satisfied",
            "same_semester_exception_used": same_sem_used,
            "level_mixing_used": mode == MODE_MIXING and cand.get("reason_tag", "").startswith("mixing_next"),
            "offering_status": "not_applicable",
            "advisory_tags": [],
            "advisor_reason_tags": advisor_tags,
            "short_reason": cand["reason_tag"],
            "source_bucket": cand["source_bucket"],
            "reason_code": out_reason_code,
            "reason_text": cand["reason_tag"],
            "credits": str(cred),
            "warning_codes": [],
            "course_state": "next_semester",
            "projection_mode": mode,
            "metadata_projection_rules_v2": True,
        }'''

new_predicted = '''        predicted_row = {
            "course_code": code,
            "course_title": co.title,
            "course_type_name": (pc.course_type_name or "").strip(),
            "curriculum_level": pc.level_bucket,
            "semester_in_level": pc.semester_in_level or "",
            "recommended_semester": pc.recommended_semester or "",
            "recommendation_priority": len(included) + 1,
            "recommendation_category": "projection_engine_v2",
            "projection_category": _projection_category_for_row(
                reason_tag=cand["reason_tag"], pc=pc, mode=mode
            ),
            "prerequisite_status": "satisfied_with_exception" if same_sem_used else "satisfied",
            "same_semester_exception_used": same_sem_used,
            "level_mixing_used": mode == MODE_MIXING and cand.get("reason_tag", "").startswith("mixing_next"),
            "offering_status": "not_applicable",
            "advisory_tags": [],
            "advisor_reason_tags": advisor_tags,
            "short_reason": cand["reason_tag"],
            "source_bucket": cand["source_bucket"],
            "reason_code": out_reason_code,
            "reason_text": cand["reason_tag"],
            "credits": str(cred),
            "warning_codes": [],
            "course_state": "next_semester",
            "projection_mode": mode,
            "metadata_projection_engine_v2": True,
        }'''

if old_predicted not in fn:
    raise SystemExit("predicted block not found")
fn = fn.replace(old_predicted, new_predicted)

old_cs = '''    cs["projection_rules_engine"] = {
        "mode": mode,
        "remaining_obligations": obligations,
        "optimistic_level_gpa": str(opt_gpa) if opt_gpa is not None else None,
        "optimistic_registered_codes_for_level_gpa": sorted(reg_codes_used),
        "mixing_cap_uses_optimistic_level_gpa": mode == MODE_MIXING,
        "max_credits_applied": str(max_credits),
        "max_courses_applied": max_courses_hard,
        "probation": probation,
    }'''

new_cs = '''    cs["projection_rules_engine"] = {
        "mode": mode,
        "remaining_obligations": obligations,
        "optimistic_level_gpa": str(opt_gpa) if opt_gpa is not None else None,
        "optimistic_registered_codes_for_level_gpa": sorted(reg_codes_used),
        "mixing_cap_uses_optimistic_level_gpa": mode == MODE_MIXING,
        "max_credits_applied": str(max_credits),
        "max_courses_applied": max_courses_hard,
        "probation": probation,
        "engine": "projection_engine_v2",
    }
    mixing_allowed = mode == MODE_MIXING
    cs["projection_engine_v2"] = {
        "engine": "projection_engine_v2",
        "curriculum_plan_id": context.curriculum_plan.pk if context.curriculum_plan else None,
        "curriculum_version": context.curriculum_plan.curriculum_version if context.curriculum_plan else "",
        "target_term": cfg.target_term,
        "current_academic_level": student.academic_level or student.level or "",
        "remaining_current_level_obligations": obligations,
        "mixing_allowed": mixing_allowed,
        "mixing_reason": (
            "Fewer than four current-level obligations remain; eligible next-level courses may be included."
            if mixing_allowed
            else (
                "Four or more current-level obligations remain; projection is current-level focused."
                if mode == MODE_CURRENT_LEVEL_ONLY
                else "Current level complete or progression-only mode."
            )
        ),
        "elective_slots_required": elective_ctx.total_slots if elective_ctx else 0,
        "elective_slots_satisfied": (elective_ctx.consumed_passed + elective_ctx.consumed_registered)
        if elective_ctx
        else 0,
        "elective_slots_remaining_for_projection": elective_ctx.remaining_for_projection if elective_ctx else 0,
        "optimistic_level_cgpa": str(opt_gpa) if opt_gpa is not None else None,
        "cap_type": (
            "probation"
            if probation
            else (
                "mixing_high"
                if mode == MODE_MIXING and opt_gpa is not None and opt_gpa >= MIXING_GPA_THRESHOLD
                else ("mixing_low" if mode == MODE_MIXING else "normal")
            )
        ),
        "credit_cap": str(max_credits),
        "course_cap": max_courses_hard,
        "total_projected_credits": str(total_cr),
        "total_projected_courses": len(included),
    }'''

if old_cs not in fn:
    raise SystemExit("cs block not found")
fn = fn.replace(old_cs, new_cs)

out_path = ROOT / "apps/advising/projection_engine_v2.py"
out_path.write_text(header + "\n\n" + fn + "\n", encoding="utf-8")
print("wrote", out_path, "chars", len(header) + len(fn))
