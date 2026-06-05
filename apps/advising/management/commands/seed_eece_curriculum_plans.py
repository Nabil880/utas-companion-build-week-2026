"""
Create or replace CurriculumPlan + CurriculumPlanCourse rows from EECE workbook
(DFY + EP / EC / COMP sheets). Persists workbook-facing degree-audit semantics:
study level (level_bucket), in-level semester (Semester 1/2), and Course Type Name.

  python manage.py seed_eece_curriculum_plans
  python manage.py seed_eece_curriculum_plans --skip-existing-plans
  python manage.py seed_eece_curriculum_plans --curriculum-version 2026
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.advising.models import CurriculumPlan, CurriculumPlanCourse as CPC
from apps.catalog.management.db_connection import check_database_connection
from apps.catalog.eece_workbook import (
    CurriculumRow,
    SHEET_TO_SPECIALIZATION,
    WorkbookCourseInfo,
    build_plan_row_sequence,
    default_workbook_path,
    effective_workbook_course_type_name,
    level_bucket_for_row,
    load_workbook_courses,
    normalize_semester_in_level,
)
from apps.catalog.models import Course

from apps.advising.computer_engineering_canonical_apply import finalize_computer_engineering_plan_after_workbook_seed
from apps.advising.electrical_engineering_canonical_apply import (
    finalize_electrical_engineering_plan_after_workbook_seed,
)
from apps.advising.electronics_communication_engineering_canonical_apply import (
    finalize_electronics_communication_engineering_plan_after_workbook_seed,
)

try:
    import openpyxl
except ImportError:
    openpyxl = None


def requirement_type_for_row(type_name: str, code: str) -> str:
    """Transitional compatibility only: derive legacy requirement_type from Course Type Name."""
    return CPC.derive_requirement_type(course_type_name=type_name, course_code=code)


ALLOWED_WORKBOOK_COURSE_TYPE_NAMES = {
    CPC.COURSE_TYPE_NAME_UNIVERSITY,
    CPC.COURSE_TYPE_NAME_COLLEGE,
    CPC.COURSE_TYPE_NAME_DEPARTMENT,
    CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_I,
    CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_II,
    CPC.COURSE_TYPE_NAME_DEPT_ELECTIVE_III,
    CPC.COURSE_TYPE_NAME_UNIVERSITY_ELECTIVE,
}

ALLOWED_LEVEL_BUCKETS = {choice[0] for choice in CPC.LEVEL_BUCKET_CHOICES}


def _validate_workbook_row(*, r: CurriculumRow, lb: str, sem_key: str, course_type_name: str) -> None:
    """
    Fail fast when workbook-derived fields cannot be mapped to the strict curriculum model.

    This intentionally avoids “helpful” inference: if the workbook row is ambiguous/invalid,
    seeding should stop so the workbook remains the single source of truth.
    """
    if not lb or lb not in ALLOWED_LEVEL_BUCKETS:
        raise ValueError(f"Unmapped/invalid Study Level for strict level_bucket: {r.study_level!r} (row code {r.code})")
    if not sem_key:
        raise ValueError(f"Missing/invalid Semester header before row {r.code} (sheet {r.sheet})")
    if not course_type_name or course_type_name not in ALLOWED_WORKBOOK_COURSE_TYPE_NAMES:
        raise ValueError(f"Invalid Course Type Name for row {r.code}: {course_type_name!r}")


class Command(BaseCommand):
    help = "Seed Academic Advising curriculum plans for EECE from the Excel workbook."

    def add_arguments(self, parser):
        parser.add_argument(
            "workbook",
            nargs="?",
            default=None,
            help='Path to .xlsx (default: BASE_DIR / "course details - EECEU.xlsx")',
        )
        parser.add_argument(
            "--curriculum-version",
            default="2026",
            dest="curriculum_version",
            help="curriculum_version stored on CurriculumPlan (default: 2026).",
        )
        parser.add_argument(
            "--skip-existing-plans",
            action="store_true",
            help="If a plan already has course rows, skip it instead of replacing from the workbook.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print what would be created without writing.",
        )
        parser.add_argument(
            "--username",
            default="",
            help="If set, set created_by / updated_by on plans to this user.",
        )

    def handle(self, *args, **options):
        if openpyxl is None:
            self.stderr.write(self.style.ERROR("Install openpyxl: pip install openpyxl"))
            return
        if not check_database_connection(self):
            return

        base = Path(settings.BASE_DIR)
        raw_path = options["workbook"]
        path = Path(raw_path) if raw_path else default_workbook_path(base)
        if not path.is_file():
            self.stderr.write(self.style.ERROR(f"Workbook not found: {path}"))
            return

        version = (options["curriculum_version"] or "2026").strip()
        skip_existing = options["skip_existing_plans"]
        dry_run = options["dry_run"]
        user = None
        uname = (options.get("username") or "").strip()
        if uname:
            User = get_user_model()
            user = User.objects.filter(username=uname).first()
            if not user:
                self.stderr.write(self.style.ERROR(f"User not found: {uname!r}"))
                return

        code_to_wb, _ = load_workbook_courses(path)

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            for main_sheet, specialization in SHEET_TO_SPECIALIZATION.items():
                self._seed_one_plan(
                    wb=wb,
                    main_sheet=main_sheet,
                    specialization=specialization,
                    curriculum_version=version,
                    skip_existing=skip_existing,
                    dry_run=dry_run,
                    user=user,
                    workbook_path=path,
                    workbook_credit_by_code=code_to_wb,
                )
        finally:
            wb.close()

    def _seed_one_plan(
        self,
        *,
        wb,
        main_sheet: str,
        specialization: str,
        curriculum_version: str,
        skip_existing: bool,
        dry_run: bool,
        user,
        workbook_path: Path,
        workbook_credit_by_code: dict[str, WorkbookCourseInfo],
    ) -> None:
        seq = build_plan_row_sequence(wb, main_sheet)
        title = f"{specialization} — EECE ({curriculum_version})"

        self.stdout.write("")
        self.stdout.write(self.style.NOTICE(f"{main_sheet} -> {specialization!r} | {len(seq)} workbook rows (no dedupe)"))

        n_linked = 0
        n_plan_only = 0
        for r in seq:
            if Course.objects.filter(code=r.code).exists():
                n_linked += 1
            else:
                n_plan_only += 1
        self.stdout.write(f"  Catalog match: {n_linked} | Plan-only (not in catalog yet): {n_plan_only}")

        plan = CurriculumPlan.objects.filter(
            specialization=specialization,
            curriculum_version=curriculum_version,
        ).first()
        if (
            plan
            and plan.plan_courses.exists()
            and skip_existing
            and not dry_run
        ):
            self.stdout.write(
                self.style.WARNING(
                    f"  Skip: plan already has courses ({specialization}, {curriculum_version}). "
                    "Omit --skip-existing-plans to replace from the workbook."
                )
            )
            return

        if dry_run:
            if plan and plan.plan_courses.exists() and skip_existing:
                self.stdout.write("  (Dry run: would skip — plan exists and --skip-existing-plans is set.)")
            for i, r in enumerate(seq):
                co = Course.objects.filter(code=r.code).first()
                lb = level_bucket_for_row(r)
                sem_key = normalize_semester_in_level(r.semester)
                credits = r.credit_hours
                if credits is None and r.code in workbook_credit_by_code:
                    credits = workbook_credit_by_code[r.code].credit_hours
                course_type_name = effective_workbook_course_type_name(r, level_bucket=lb, sem_key=sem_key)
                src = f"catalog:{co.code}" if co else f"planned:{r.code}"
                try:
                    _validate_workbook_row(r=r, lb=lb, sem_key=sem_key, course_type_name=course_type_name)
                    ok = "OK"
                except Exception as exc:
                    ok = f"INVALID ({exc})"
                self.stdout.write(
                    f"  [{i}] {src} | type={course_type_name!r} | level={lb!r} | sem={sem_key!r} | "
                    f"credits={credits!r} | pre={r.prerequisite_code!r} | co={r.corequisite_code!r} | {ok}"
                )
            return

        if not seq:
            self.stdout.write(self.style.WARNING("  No workbook rows; nothing seeded."))
            return

        notes = f"Seeded from {workbook_path.name} sheet {main_sheet} + DFY."
        with transaction.atomic():
            defaults = {
                "title": title,
                "active": True,
                "notes": notes,
            }
            if user:
                defaults["created_by"] = user
                defaults["updated_by"] = user
            plan, created = CurriculumPlan.objects.get_or_create(
                specialization=specialization,
                curriculum_version=curriculum_version,
                defaults=defaults,
            )
            if not created:
                plan.title = title
                plan.notes = notes
                plan.active = True
                if user:
                    plan.updated_by = user
                plan.save(update_fields=["title", "notes", "active", "updated_by"])

            plan.plan_courses.all().delete()

            for display_order, r in enumerate(seq):
                co = Course.objects.filter(code=r.code).first()
                lb = level_bucket_for_row(r)
                title_wb = (r.title or "").strip()[:255]
                sem_key = normalize_semester_in_level(r.semester)
                credits = r.credit_hours
                if credits is None and r.code in workbook_credit_by_code:
                    credits = workbook_credit_by_code[r.code].credit_hours
                recommended_semester = ""
                if sem_key == CPC.SEMESTER_IN_LEVEL_1:
                    recommended_semester = "Semester 1"
                elif sem_key == CPC.SEMESTER_IN_LEVEL_2:
                    recommended_semester = "Semester 2"
                course_type_name = effective_workbook_course_type_name(r, level_bucket=lb, sem_key=sem_key)
                rt = requirement_type_for_row(course_type_name, r.code)
                _validate_workbook_row(r=r, lb=lb, sem_key=sem_key, course_type_name=course_type_name)
                if co:
                    CPC.objects.create(
                        plan=plan,
                        course=co,
                        planned_course_code="",
                        planned_course_title="",
                        level_bucket=lb,
                        semester_in_level=sem_key,
                        recommended_semester=recommended_semester,
                        course_type_name=course_type_name,
                        credit_hours=credits,
                        prerequisite_code=(r.prerequisite_code or "")[:255],
                        corequisite_code=(r.corequisite_code or "")[:255],
                        course_type_category=CPC.derive_course_type_category(course_type_name=course_type_name, course_code=r.code),
                        requirement_type=rt,
                        display_order=display_order,
                        active=True,
                        available_for_next_projection_cycle=True,
                    )
                else:
                    CPC.objects.create(
                        plan=plan,
                        course=None,
                        planned_course_code=r.code,
                        planned_course_title=title_wb or r.code,
                        level_bucket=lb,
                        semester_in_level=sem_key,
                        recommended_semester=recommended_semester,
                        course_type_name=course_type_name,
                        credit_hours=credits,
                        prerequisite_code=(r.prerequisite_code or "")[:255],
                        corequisite_code=(r.corequisite_code or "")[:255],
                        course_type_category=CPC.derive_course_type_category(course_type_name=course_type_name, course_code=r.code),
                        requirement_type=rt,
                        display_order=display_order,
                        active=True,
                        available_for_next_projection_cycle=True,
                    )

        self.stdout.write(self.style.SUCCESS(f"  Seeded {len(seq)} plan rows for {specialization}."))

        canon_stats = finalize_computer_engineering_plan_after_workbook_seed(
            specialization=specialization,
            curriculum_version=curriculum_version,
            dry_run=dry_run,
        )
        if canon_stats is not None:
            self.stdout.write(
                self.style.NOTICE(
                    "  Computer Engineering canonical patch applied "
                    f"(curriculum_version={curriculum_version!r}): {canon_stats}"
                )
            )

        ece_canon_stats = finalize_electronics_communication_engineering_plan_after_workbook_seed(
            specialization=specialization,
            curriculum_version=curriculum_version,
            dry_run=dry_run,
        )
        if ece_canon_stats is not None:
            self.stdout.write(
                self.style.NOTICE(
                    "  Electronics and Communication Engineering canonical patch applied "
                    f"(curriculum_version={curriculum_version!r}): {ece_canon_stats}"
                )
            )

        ee_canon_stats = finalize_electrical_engineering_plan_after_workbook_seed(
            specialization=specialization,
            curriculum_version=curriculum_version,
            dry_run=dry_run,
        )
        if ee_canon_stats is not None:
            self.stdout.write(
                self.style.NOTICE(
                    "  Electrical Engineering canonical patch applied "
                    f"(curriculum_version={curriculum_version!r}): {ee_canon_stats}"
                )
            )
