# Data repair: CE 2026 MATH3121 prerequisite snapshot MATH2100 -> MATH2110 (registrar-approved).

from django.db import migrations
from django.db.models import Q


def forwards(apps, schema_editor):
    CurriculumPlan = apps.get_model("advising", "CurriculumPlan")
    CurriculumPlanCourse = apps.get_model("advising", "CurriculumPlanCourse")

    plans = CurriculumPlan.objects.filter(
        specialization="Computer Engineering",
        curriculum_version="2026",
        active=True,
    )
    for plan in plans:
        qs = CurriculumPlanCourse.objects.filter(plan=plan, active=True).filter(
            Q(course__code="MATH3121") | Q(planned_course_code="MATH3121")
        )
        for row in qs.select_related("course"):
            raw = (row.prerequisite_code or "").strip()
            if not raw:
                continue
            upper_flat = raw.upper().replace(" ", "")
            # Single-token legacy wrong code
            if upper_flat == "MATH2100":
                row.prerequisite_code = "MATH2110"
                row.save(update_fields=["prerequisite_code", "updated_at"])
                continue
            # Combined prerequisites: replace legacy token only
            parts = [p.strip().upper() for p in raw.replace(" AND ", " and ").split(" and ") if p.strip()]
            if "MATH2100" in parts:
                new_parts = ["MATH2110" if p == "MATH2100" else p for p in parts]
                row.prerequisite_code = " and ".join(new_parts)
                row.save(update_fields=["prerequisite_code", "updated_at"])


def backwards(apps, schema_editor):
    # Forward-only repair.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("advising", "0044_repair_official_curriculum_course_type_names"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
