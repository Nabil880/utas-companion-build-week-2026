from __future__ import annotations

from django.db import migrations, models


def _infer_semester_key(raw: str) -> str:
    """
    Best-effort legacy inference:
    - Fall -> SEM1
    - Spring -> SEM2
    - "Semester 1/2" (or Sem 1/2) -> SEM1/SEM2
    """
    t = " ".join(str(raw or "").strip().upper().split())
    if not t:
        return ""
    if "SEMESTER 1" in t or "SEM 1" in t:
        return "SEM1"
    if "SEMESTER 2" in t or "SEM 2" in t:
        return "SEM2"
    if t in {"FALL", "AUTUMN"}:
        return "SEM1"
    if t in {"SPRING"}:
        return "SEM2"
    return ""


def _legacy_course_type_name_from_requirement(requirement_type: str) -> str:
    rt = (requirement_type or "").strip().upper()
    return {
        "ENGLISH": "English",
        "FOUNDATION": "College",
        "COLLEGE": "College",
        "DEPARTMENT": "Department",
        "SPECIALIZATION": "Department",
        "SUPPORT": "University",
        "ELECTIVE": "Elective",
    }.get(rt, "")


def forwards(apps, schema_editor):
    CPC = apps.get_model("advising", "CurriculumPlanCourse")
    qs = CPC.objects.all().only(
        "id",
        "recommended_semester",
        "semester_in_level",
        "course_type_name",
        "course_type_category",
        "requirement_type",
        "available_for_next_projection_cycle",
    )
    for pc in qs.iterator():
        changed = False

        if not (pc.available_for_next_projection_cycle is True):
            pc.available_for_next_projection_cycle = True
            changed = True

        if not (pc.semester_in_level or "").strip():
            inferred = _infer_semester_key(pc.recommended_semester)
            if inferred:
                pc.semester_in_level = inferred
                changed = True

        # Keep legacy field in a stricter shape when inferable so stage parsing stays consistent.
        if (pc.semester_in_level or "").strip() in {"SEM1", "SEM2"}:
            normalized = "Semester 1" if pc.semester_in_level == "SEM1" else "Semester 2"
            if (pc.recommended_semester or "").strip() != normalized:
                pc.recommended_semester = normalized
                changed = True

        if not (pc.course_type_name or "").strip():
            legacy_name = _legacy_course_type_name_from_requirement(pc.requirement_type)
            if legacy_name:
                pc.course_type_name = legacy_name
                changed = True

        if changed:
            pc.save(
                update_fields=[
                    "recommended_semester",
                    "semester_in_level",
                    "course_type_name",
                    "available_for_next_projection_cycle",
                    "updated_at",
                ]
            )


def backwards(apps, schema_editor):
    # Non-destructive rollback: leave filled fields as-is.
    return


class Migration(migrations.Migration):
    dependencies = [
        ("advising", "0033_registrar_projection_request_scope"),
    ]

    operations = [
        migrations.AddField(
            model_name="curriculumplancourse",
            name="semester_in_level",
            field=models.CharField(blank=True, choices=[("SEM1", "Semester 1"), ("SEM2", "Semester 2")], db_index=True, max_length=16),
        ),
        migrations.AddField(
            model_name="curriculumplancourse",
            name="course_type_name",
            field=models.CharField(blank=True, db_index=True, help_text="Workbook-facing Course Type Name (e.g. Department Elective II).", max_length=128),
        ),
        migrations.AddField(
            model_name="curriculumplancourse",
            name="course_type_category",
            field=models.CharField(
                blank=True,
                choices=[
                    ("UNIVERSITY", "University"),
                    ("COLLEGE", "College"),
                    ("DEPARTMENT", "Department"),
                    ("DEPARTMENT_ELECTIVE", "Department elective"),
                    ("UNIVERSITY_ELECTIVE", "University elective"),
                    ("OTHER_ELECTIVE", "Other elective"),
                    ("ENGLISH", "English"),
                    ("OTHER", "Other"),
                ],
                db_index=True,
                help_text="Optional internal normalized category derived from Course Type Name.",
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name="curriculumplancourse",
            name="available_for_next_projection_cycle",
            field=models.BooleanField(default=True, help_text="If false, the row remains in the curriculum but is excluded from next-cycle elective selection/projection."),
        ),
        migrations.RunPython(forwards, backwards),
    ]

