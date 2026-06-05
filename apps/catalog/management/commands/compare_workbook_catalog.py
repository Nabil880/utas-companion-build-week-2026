"""
Compare course codes in an EECE curriculum Excel workbook to catalog_course.

Reads per course row: code (A), title (B), prerequisite code (I), co-requisite code (J),
prerequisite / corequisite course name (K) — 0-based columns 0–1 and 8–10.

  python manage.py compare_workbook_catalog
  python manage.py compare_workbook_catalog --csv eece_workbook_vs_catalog.csv

Optional:

  python manage.py compare_workbook_catalog --unit EECE
"""
from __future__ import annotations

import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.catalog.eece_workbook import load_workbook_courses
from apps.catalog.models import Course

try:
    import openpyxl
except ImportError:
    openpyxl = None


def _trunc(s: str, max_len: int) -> str:
    s = s.replace("\n", " ").strip()
    if len(s) <= max_len:
        return s
    if max_len <= 3:
        return s[:max_len]
    return s[: max_len - 3] + "..."


class Command(BaseCommand):
    help = "Table: workbook course code, title, prerequisites, and whether it exists in the catalog."

    def add_arguments(self, parser):
        parser.add_argument(
            "workbook",
            nargs="?",
            default=None,
            help='Path to .xlsx (default: BASE_DIR / "course details - EECEU.xlsx")',
        )
        parser.add_argument(
            "--unit",
            default="",
            help="If set, a course counts as in-catalog only if unit contains this substring (case-insensitive).",
        )
        parser.add_argument(
            "--csv",
            metavar="FILE",
            default="",
            help="Also write the same table to this CSV path (UTF-8).",
        )
        parser.add_argument(
            "--no-summary",
            action="store_true",
            help="Skip the workbook-only / catalog-only code lists at the end.",
        )

    def handle(self, *args, **options):
        if openpyxl is None:
            self.stderr.write(self.style.ERROR("Install openpyxl: pip install openpyxl"))
            return

        base = Path(settings.BASE_DIR)
        raw_path = options["workbook"]
        path = Path(raw_path) if raw_path else base / "course details - EECEU.xlsx"
        if not path.is_file():
            self.stderr.write(self.style.ERROR(f"Workbook not found: {path}"))
            return

        code_to_info, per_sheet = load_workbook_courses(path)

        qs = Course.objects.all()
        unit_filter = (options.get("unit") or "").strip()
        if unit_filter:
            qs = qs.filter(unit__icontains=unit_filter)
        db_codes = set(qs.values_list("code", flat=True))

        # (code, title, yn, pre, co, pname)
        rows_out: list[tuple[str, str, str, str, str, str]] = []
        for code in sorted(code_to_info.keys()):
            info = code_to_info[code]
            in_cat = "Yes" if code in db_codes else "No"
            rows_out.append(
                (
                    code,
                    info.title,
                    in_cat,
                    info.prereq_code,
                    info.coreq_code,
                    info.prereq_course_name,
                )
            )

        self.stdout.write(self.style.NOTICE(f"Workbook: {path}"))
        self.stdout.write(f"Sheets: {', '.join(per_sheet.keys())}")
        for name, codes in per_sheet.items():
            self.stdout.write(f"  {name}: {len(codes)} course rows (unique codes on this sheet)")
        self.stdout.write("")
        cat_scope = f"catalog (unit contains {unit_filter!r})" if unit_filter else "catalog"
        n_yes = sum(1 for r in rows_out if r[2] == "Yes")
        n_no = sum(1 for r in rows_out if r[2] == "No")
        self.stdout.write(
            f"Unique codes in workbook: {len(code_to_info)} | "
            f"In {cat_scope}: {n_yes} | Not in {cat_scope}: {n_no}"
        )
        self.stdout.write("")
        self.stdout.write(
            "Columns: Prereq / Co-req = course codes from workbook; "
            "Prereq name = label in column K (varies by sheet)."
        )
        self.stdout.write("")

        w_code, w_yn, w_pre, w_co, w_pname, w_title = 12, 11, 14, 14, 22, 32
        sep = " | "
        header = (
            "Code".ljust(w_code)
            + sep
            + "In catalog?".ljust(w_yn)
            + sep
            + "Prereq".ljust(w_pre)
            + sep
            + "Co-req".ljust(w_co)
            + sep
            + "Prereq name".ljust(w_pname)
            + sep
            + "Title (workbook)"
        )
        self.stdout.write(header)
        self.stdout.write("-" * min(160, len(header) + 20))
        for code, title, yn, pre, co, pname in rows_out:
            line = (
                code.ljust(w_code)
                + sep
                + yn.ljust(w_yn)
                + sep
                + _trunc(pre, w_pre).ljust(w_pre)
                + sep
                + _trunc(co, w_co).ljust(w_co)
                + sep
                + _trunc(pname, w_pname).ljust(w_pname)
                + sep
                + _trunc(title, w_title)
            )
            self.stdout.write(line)

        csv_path = (options.get("csv") or "").strip()
        if csv_path:
            out_p = Path(csv_path)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            with open(out_p, "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(
                    [
                        "course_code",
                        "title_workbook",
                        "in_catalog",
                        "prerequisite_code",
                        "corequisite_code",
                        "prerequisite_course_name",
                    ]
                )
                for code, title, yn, pre, co, pname in rows_out:
                    w.writerow([code, title, yn, pre, co, pname])
            self.stdout.write("")
            self.stdout.write(self.style.SUCCESS(f"Wrote CSV: {out_p.resolve()}"))

        if options.get("no_summary"):
            return

        workbook_codes = set(code_to_info.keys())
        missing_in_db = sorted(workbook_codes - db_codes)
        only_in_db = sorted(db_codes - workbook_codes)

        self.stdout.write("")
        self.stdout.write(self.style.WARNING(f"Workbook codes not in {cat_scope} ({len(missing_in_db)}):"))
        for c in missing_in_db:
            self.stdout.write(f"  {c}")
        self.stdout.write("")
        self.stdout.write(self.style.WARNING(f"In {cat_scope}, not in workbook ({len(only_in_db)}):"))
        for c in only_in_db:
            self.stdout.write(f"  {c}")
