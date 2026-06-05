from __future__ import annotations

from django.db import migrations


def forwards(apps, schema_editor):
    """
    Align persisted curriculum rows with workbook semantics used by the advising Curriculum Board:
    backfill semester_in_level, snapshot credits where missing, fix shorthand Department Elective mapping,
    and DSY university-elective codes where the workbook column read as University.
    """
    # Historical models only for ORM access — avoids joining live Course columns (e.g. columns added after 0037).
    CPC = apps.get_model("advising", "CurriculumPlanCourse")
    Course = apps.get_model("catalog", "Course")
    from apps.advising.models import CurriculumPlanCourse as CPC_Live
    from apps.catalog.eece_workbook import normalize_semester_in_level

    def catalog_code(pc):
        if not pc.course_id:
            return ""
        try:
            return (Course.objects.only("code").get(pk=pc.course_id).code or "")
        except Course.DoesNotExist:
            return ""

    # 1) semester_in_level from recommended_semester when blank
    for pc in CPC.objects.filter(semester_in_level="").iterator(chunk_size=400):
        inferred = normalize_semester_in_level(pc.recommended_semester or "")
        if not inferred:
            continue
        normalized_rec = "Semester 1" if inferred == CPC_Live.SEMESTER_IN_LEVEL_1 else "Semester 2"
        CPC.objects.filter(pk=pc.pk).update(
            semester_in_level=inferred,
            recommended_semester=normalized_rec,
        )

    # 2) workbook snapshot credits: fill from catalog when CPC row never stored credits
    for pc in CPC.objects.filter(credit_hours__isnull=True).iterator(chunk_size=400):
        if not pc.course_id:
            continue
        try:
            c = Course.objects.only("credit_hours").get(pk=pc.course_id)
        except Course.DoesNotExist:
            continue
        if c.credit_hours is not None:
            CPC.objects.filter(pk=pc.pk).update(credit_hours=c.credit_hours)

    # 3) Bachelor + Department Elective I → II / III by semester (sheet repeats "I" for both bachelor semesters)
    qs = CPC.objects.filter(
        level_bucket=CPC_Live.LEVEL_BUCKET_BACHELOR,
        course_type_name=CPC_Live.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
    )
    for pc in qs.iterator(chunk_size=400):
        entry = (catalog_code(pc) if pc.course_id else pc.planned_course_code or "").strip()
        if pc.semester_in_level == CPC_Live.SEMESTER_IN_LEVEL_1:
            pc.course_type_name = CPC_Live.COURSE_TYPE_NAME_DEPT_ELECTIVE_II
        elif pc.semester_in_level == CPC_Live.SEMESTER_IN_LEVEL_2:
            pc.course_type_name = CPC_Live.COURSE_TYPE_NAME_DEPT_ELECTIVE_III
        else:
            continue
        pc.requirement_type = CPC_Live.derive_requirement_type(
            course_type_name=pc.course_type_name, course_code=entry
        )
        pc.course_type_category = CPC_Live.derive_course_type_category(
            course_type_name=pc.course_type_name, course_code=entry
        )
        pc.save(update_fields=["course_type_name", "requirement_type", "course_type_category", "updated_at"])

    # 4) Diploma Second Year university-elective slots labeled University on some imports
    for pc in CPC.objects.filter(
        level_bucket=CPC_Live.LEVEL_BUCKET_DSY,
        course_type_name=CPC_Live.COURSE_TYPE_NAME_UNIVERSITY,
    ).iterator(chunk_size=400):
        entry = ((catalog_code(pc) if pc.course_id else pc.planned_course_code) or "").strip().upper()
        if entry.startswith(("UNCS", "UNPR", "UNGL", "UNHU", "UNSS")):
            pc.course_type_name = CPC_Live.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE
            pc.requirement_type = CPC_Live.derive_requirement_type(
                course_type_name=pc.course_type_name, course_code=entry
            )
            pc.course_type_category = CPC_Live.derive_course_type_category(
                course_type_name=pc.course_type_name, course_code=entry
            )
            pc.save(update_fields=["course_type_name", "requirement_type", "course_type_category", "updated_at"])


def backwards(apps, schema_editor):
    return


class Migration(migrations.Migration):
    dependencies = [
        ("advising", "0037_workbook_course_title"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
