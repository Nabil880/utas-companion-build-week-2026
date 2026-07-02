"""
Local validation helper for official invigilation-duty PDFs.

Usage:
  docker compose exec web python manage.py validate_invigilation_pdf \\
      "Final Exam invigilation duty sem2 2025 26 Final draft.pdf"
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.exams_invigilation.models import PdfExtractionIssue
from apps.exams_invigilation.parser.duty_code_classifier import CLASS_REGULAR_EXAM_INDEX
from apps.exams_invigilation.parser.issue_refinement import count_true_primary_blockers
from apps.exams_invigilation.parser.pdf_invigilation_parser import parse_invigilation_pdf


class Command(BaseCommand):
    help = "Parse an official invigilation PDF and print index-first recovery summary."

    def add_arguments(self, parser):
        parser.add_argument("pdf_path", nargs="?", default="")

    def handle(self, *args, **options):
        rel = (options.get("pdf_path") or "").strip()
        if not rel:
            raise CommandError("Provide a PDF path relative to the project root.")

        candidate = Path(rel)
        if not candidate.is_absolute():
            candidate = Path(settings.BASE_DIR) / candidate
        if not candidate.is_file():
            raise CommandError(f"PDF not found: {candidate}")

        result = parse_invigilation_pdf(candidate.read_bytes())
        processor = result.processor_result
        chart = result.chart_result
        reconciliation = result.reconciliation_result
        recovery = result.recovery_summary or {}
        merge = result.merge_summary or {}
        special = result.special_session_summary or {}
        summary = reconciliation.summary if reconciliation else {}

        blocking = [i for i in processor.issues if i.severity == PdfExtractionIssue.SEVERITY_BLOCKING]
        warnings = [i for i in processor.issues if i.severity == PdfExtractionIssue.SEVERITY_WARNING]
        true_blockers = count_true_primary_blockers(processor)

        total_chart_regular = 0
        special_column_cells = 0
        if chart and chart.chart_found:
            for row in chart.rows:
                for cell in row.cells:
                    if cell.code_classification == CLASS_REGULAR_EXAM_INDEX:
                        total_chart_regular += 1
                    if cell.is_special_session and cell.code_classification == CLASS_REGULAR_EXAM_INDEX:
                        special_column_cells += 1

        self.stdout.write(f"PDF: {candidate.name}")
        self.stdout.write(f"Parser version: {result.parser_version}")
        self.stdout.write("--- Schedule ---")
        self.stdout.write(f"Sessions: {len(processor.sessions)}")
        self.stdout.write(f"Duties: {len(processor.duties)}")
        self.stdout.write(f"Assignments: {len(processor.assignments)}")
        if result.index_map_summary:
            self.stdout.write(f"Index map size: {result.index_map_summary.get('total_indexes', 0)}")
            self.stdout.write(
                "Recovered by method: "
                + str(result.index_map_summary.get("recovered_by_method", {}))
            )
        self.stdout.write("--- Chart linking ---")
        self.stdout.write(f"Total regular chart codes (cells): {total_chart_regular}")
        self.stdout.write(f"Special-session column cells: {special_column_cells}")
        self.stdout.write(f"Linked before recovery: {recovery.get('chart_codes_linked_before', 0)}")
        self.stdout.write(f"Linked after recovery: {recovery.get('chart_codes_linked_after', 0)}")
        self.stdout.write(f"Chart suggestions: {summary.get('chart_suggestions_count', 0)}")
        self.stdout.write(f"Chart suggestions auto-applied: {summary.get('chart_suggestions_auto_applied', 0)}")
        self.stdout.write("--- Index recovery ---")
        self.stdout.write(f"Indexes recovered on rows: {recovery.get('indexes_recovered_on_rows', 0)}")
        self.stdout.write(f"Duties added from index map: {recovery.get('recovered_duties_added', 0)}")
        self.stdout.write(
            f"MISSING_EXAM_INDEX before merge: {recovery.get('missing_exam_index_before', '?')}"
        )
        self.stdout.write(
            f"MISSING_INVIGILATOR before merge: {recovery.get('missing_invigilator_before', '?')}"
        )
        self.stdout.write("--- Duty merge ---")
        self.stdout.write(
            f"Duplicate indexes before/after merge: "
            f"{merge.get('duplicate_indexes_before', '?')}/{merge.get('duplicate_indexes_after', '?')}"
        )
        self.stdout.write(f"Merge groups: {merge.get('groups_merged', 0)}")
        self.stdout.write(
            f"Fragments merged: {merge.get('fragments_merged', 0)}"
        )
        self.stdout.write(
            f"MISSING_EXAM_INDEX merged fragments (info): "
            f"{sum(1 for i in processor.issues if i.issue_code == 'MISSING_EXAM_INDEX_MERGED_FRAGMENT')}"
        )
        self.stdout.write(
            f"MISSING_INVIGILATOR merged fragments (info): "
            f"{sum(1 for i in processor.issues if i.issue_code == 'MISSING_INVIGILATOR_MERGED_FRAGMENT')}"
        )
        for example in merge.get("merged_index_examples", [])[:5]:
            self.stdout.write(
                f"  {example.get('exam_index')} primary row {example.get('primary_row')} "
                f"({example.get('fragments')} fragments)"
            )
        self.stdout.write("--- Special sessions ---")
        self.stdout.write(f"Special session codes parsed: {special.get('special_session_codes_parsed', 0)}")
        self.stdout.write(f"Chart-only special duties added: {special.get('special_session_duties_added', 0)}")
        eseries = special.get("eseries_status", {})
        for code in ("E1", "E2", "E3", "E4"):
            item = eseries.get(code)
            if not item:
                self.stdout.write(f"{code}: not found in special-session column")
                continue
            staff = ", ".join(item.get("staff_names", []))
            self.stdout.write(
                f"{code}: {item.get('link_status')} — {staff} — "
                f"{item.get('raw_date_label', '')} {item.get('raw_session_label', '')} — "
                f"{item.get('reason', '')}"
            )
        self.stdout.write("--- Issues ---")
        self.stdout.write(f"Blocking before refinement: {summary.get('blocking_before_refinement', '?')}")
        self.stdout.write(f"Blocking after refinement: {summary.get('blocking_after_refinement', len(blocking))}")
        self.stdout.write(f"Blocking issues (all): {len(blocking)}")
        self.stdout.write(f"Warning issues: {len(warnings)}")
        if blocking:
            self.stdout.write("Blocking codes: " + str(dict(Counter(i.issue_code for i in blocking))))
        self.stdout.write("True primary blockers:")
        for code, count in true_blockers.items():
            if count:
                self.stdout.write(f"  {code}: {count}")
        if blocking:
            self.stdout.write("Remaining blocker examples:")
            for issue in blocking[:8]:
                self.stdout.write(f"  [{issue.issue_code}] {issue.message[:140]}")

        from collections import Counter as _Counter

        assignment_status = _Counter(a.get("match_status", "UNMATCHED") for a in processor.assignments)
        unique_raw_names = {a.get("staff_name_raw", "").strip() for a in processor.assignments if a.get("staff_name_raw")}
        self.stdout.write("--- Staff matching (parse-time) ---")
        self.stdout.write(f"Unique invigilator names: {len(unique_raw_names)}")
        self.stdout.write(f"Assignment match statuses: {dict(assignment_status)}")
        if chart and chart.chart_found:
            chart_status = _Counter(row.match_status for row in chart.rows if row.staff_name_raw)
            self.stdout.write(f"Chart row match statuses: {dict(chart_status)}")

        from apps.exams_invigilation.services.staff_matching import BULK_CONFIRM_THRESHOLD, suggest_staff_candidates
        from apps.exams_invigilation.services.staff_matching_review_services import _high_confidence_candidate
        from apps.exams_invigilation.models import InvigilationStaffNameMatch

        class _Record:
            def __init__(self, raw_name, mobile=""):
                self.raw_name = raw_name
                self.status = InvigilationStaffNameMatch.STATUS_PENDING
                self.auto_match_status = "UNMATCHED"

        bulk_eligible = 0
        for raw in sorted(unique_raw_names):
            rec = _Record(raw)
            candidates = suggest_staff_candidates(raw, mobile="")
            ok, _, _ = _high_confidence_candidate(rec, candidates, threshold=BULK_CONFIRM_THRESHOLD)
            if ok:
                bulk_eligible += 1
        self.stdout.write("--- Bulk matching preview (parse-time estimate) ---")
        self.stdout.write(f"Threshold: {BULK_CONFIRM_THRESHOLD}")
        self.stdout.write(f"High-confidence bulk-eligible unique names: {bulk_eligible}")

        chart_unlinked_before = summary.get("unlinked_regular_code_count")
        if chart_unlinked_before is not None:
            remaining_unlinked = sum(1 for i in blocking if i.issue_code == "CHART_CODE_UNLINKED")
            self.stdout.write(
                f"CHART_CODE_UNLINKED before/after: {chart_unlinked_before}/{remaining_unlinked}"
            )

        scope = summary.get("schedule_only_by_scope", {})
        if scope:
            self.stdout.write("Schedule-only indexes by classification:")
            for key, count in scope.items():
                self.stdout.write(f"  {key}: {count}")

        candidates = recovery.get("recovered_index_candidates", [])
        if candidates:
            self.stdout.write("Recovered index examples:")
            for item in candidates[:5]:
                self.stdout.write(
                    f"  {item.get('exam_index')} {item.get('course_code', '')} "
                    f"({item.get('source_method')}, confidence {item.get('confidence')})"
                )

        if chart and chart.chart_found and reconciliation:
            from apps.exams_invigilation.parser.duty_code_classifier import normalize_duty_code

            duties_by_index = {}
            for duty in processor.duties:
                if duty.get("row_kind") == "SPECIAL_SESSION_CHART_ONLY":
                    continue
                idx = normalize_duty_code(duty.get("exam_index", ""))
                if idx:
                    duties_by_index[idx] = duty
            unresolved = []
            for row in chart.rows:
                for cell in row.cells:
                    if cell.code_classification != CLASS_REGULAR_EXAM_INDEX:
                        continue
                    if cell.is_special_session:
                        continue
                    if cell.duty_code_normalized not in duties_by_index:
                        unresolved.append(
                            (cell.duty_code_normalized, row.staff_name_raw, cell.date_label, cell.session_label)
                        )
            if unresolved:
                self.stdout.write("Unresolved regular chart codes (sample):")
                for code, staff, date_label, session in unresolved[:8]:
                    self.stdout.write(f"  {code} / {staff} / {date_label} {session}")
