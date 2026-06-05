"""
Deployment preflight: read-only validation of active curriculum plans and dry-run Projection Engine v2.

Does not modify curriculum rows, does not seed/repair from canonical Python tables, and does not
persist projection runs.
"""

from __future__ import annotations

import sys
from collections import defaultdict

from django.core.management.base import BaseCommand

from apps.advising.advising_preflight_audit import (
    DEFAULT_ALLOWED_EXTERNAL_PREREQ_CODES,
    PreflightIssue,
    PreflightResult,
    audit_active_plan_integrity,
    audit_elective_structure,
    audit_prerequisites_for_plan,
    audit_projection_invariants,
    audit_student_input_confidence,
    parse_term_to_projection_constant,
    run_projection_engine_v2_dry,
    summarize_counts,
    write_csv,
)
from apps.advising.advising_profile_resolution import (
    ActiveAdvisingProfileResolution,
    resolve_active_advising_profile,
)
from apps.advising.models import AdvisingStudentProfile, CurriculumPlan
from apps.advising.course_equivalencies import canonicalize_advising_course_code


class Command(BaseCommand):
    help = "Read-only preflight audit of active curriculum plans and dry-run Projection Engine v2 output."

    def add_arguments(self, parser):
        parser.add_argument(
            "--specialization",
            default="",
            help="Limit to one specialization (exact string on CurriculumPlan). Also disambiguates duplicate profiles.",
        )
        parser.add_argument(
            "--all-active-plans",
            action="store_true",
            help="Include all active curriculum plans (optionally filtered by --specialization).",
        )
        parser.add_argument(
            "--all-students",
            action="store_true",
            help="Run student + projection checks for each distinct student_id (one resolved profile each).",
        )
        parser.add_argument(
            "--student-id",
            default="",
            help="Run student + projection checks for a single student_id.",
        )
        parser.add_argument(
            "--term",
            default="",
            help='Target term label (e.g. "2026 Fall" or "FALL"); default ANY.',
        )
        parser.add_argument(
            "--fail-on-warning",
            action="store_true",
            help="Exit 1 if any warning-level issue is present.",
        )
        parser.add_argument(
            "--output-csv",
            default="",
            help="Write issues to this CSV path.",
        )
        parser.add_argument(
            "--show-profile-candidates",
            action="store_true",
            help="With --student-id, print full candidate profile rows (pk, advisor, validity).",
        )

    def _print_profile_resolution_stdout(
        self,
        resolution: ActiveAdvisingProfileResolution,
        *,
        show_profile_candidates: bool,
    ) -> None:
        self.stdout.write(f"\n[PROFILE RESOLUTION] student_id={resolution.student_id!r} status={resolution.status}")
        if resolution.ambiguity_detail:
            self.stdout.write(f"  detail: {resolution.ambiguity_detail}")
        for c in resolution.candidates:
            line = (
                f"  candidate pk={c.profile_pk} advisor_id={c.advisor_id} spec={c.specialization!r} "
                f"valid={c.is_valid_for_projection} reason={c.invalid_reason or '-'}"
            )
            if show_profile_candidates:
                line += (
                    f" transcript={c.has_transcript_artifact} active_plan={c.has_active_plan_for_spec} "
                    f"updated_at={c.updated_at_iso}"
                )
            self.stdout.write(line)
        if resolution.resolved:
            self.stdout.write(
                f"  ACTIVE resolved profile pk={resolution.resolved.pk} "
                f"specialization={resolution.resolved.specialization!r}"
            )
        if resolution.ignored_invalid:
            self.stdout.write(
                f"  ignored incomplete: {len(resolution.ignored_invalid)} profile(s) "
                f"(pk list: {[c.profile_pk for c in resolution.ignored_invalid]})"
            )
        if resolution.superseded_valid:
            self.stdout.write(
                f"  superseded valid duplicate(s): pk={[c.profile_pk for c in resolution.superseded_valid]}"
            )

    def _emit_duplicate_resolution_issues(
        self, result: PreflightResult, resolution: ActiveAdvisingProfileResolution
    ) -> None:
        sid = resolution.student_id
        for c in resolution.ignored_invalid:
            result.add(
                check_type="preflight_duplicate_profile_ignored_incomplete",
                severity="warning",
                message=(
                    f"Ignored incomplete duplicate profile pk={c.profile_pk} "
                    f"advisor_id={c.advisor_id} ({c.invalid_reason or 'invalid'})"
                ),
                student_id=sid,
            )
        for c in resolution.superseded_valid:
            result.add(
                check_type="preflight_duplicate_profile_superseded",
                severity="info",
                message=(
                    f"Superseded valid duplicate profile pk={c.profile_pk} advisor_id={c.advisor_id} "
                    "(newer canonical profile chosen)"
                ),
                student_id=sid,
            )

    def _run_student_projection_checks(
        self,
        *,
        student: AdvisingStudentProfile,
        term,
        result: PreflightResult,
        verbose_single_student: bool,
    ) -> None:
        self.stdout.write(f"\n[STUDENT] {student.student_id} · {student.specialization}")
        plan = (
            CurriculumPlan.objects.filter(active=True, specialization=student.specialization)
            .order_by("-updated_at")
            .first()
        )
        st = audit_student_input_confidence(student, plan, result=result) or {}
        if verbose_single_student:
            self.stdout.write(f"  profile pk={st.get('profile_pk')} updated_at={st.get('profile_updated_at')}")
            self.stdout.write(
                f"  transcript artifact: id={st.get('transcript_artifact_id')} "
                f"name={st.get('transcript_artifact_original_name')} "
                f"created_at={st.get('transcript_artifact_created_at')}"
            )
            self.stdout.write(
                f"  freshness: transcript_imported_at={st.get('transcript_imported_at')} "
                f"transcript_refreshed_at={st.get('transcript_refreshed_at')}"
            )
            if st.get("profile_updated_before_artifact_created"):
                self.stdout.write(
                    "  note: profile.updated_at < artifact.created_at (investigate if profile failed to save after import)."
                )
            self.stdout.write(f"  PDF text chars: {st.get('artifact_pdf_text_chars')} ")
            self.stdout.write(
                f"  parser attempts: context={st.get('transcript_parser_context_builder_attempt_count')} "
                f"artifact_reparse={st.get('transcript_parser_direct_reparse_attempt_count')} "
                f"mismatch={st.get('transcript_parser_count_mismatch')}"
            )
            gaps = st.get("transcript_parse_gap_codes_vs_loose_heuristic") or []
            if gaps:
                self.stdout.write(f"  PROFILE_STALE_OR_PARSE_INCOMPLETE gap codes (heuristic): {gaps}")
            self.stdout.write(
                f"  full-transcript passed distinct codes: {st.get('transcript_passed_distinct_codes_count')}"
            )
            self.stdout.write(
                f"  UNEN1203 passed in full transcript history: {st.get('UNEN1203_passed_in_full_transcript_history')}"
            )
            pairs = st.get("mapped_legacy_equivalents") or []
            if pairs:
                self.stdout.write(f"  mapped legacy equivalents this transcript: {pairs[:12]}")
            um = st.get("unmapped_legacy_watchlist_hits") or []
            if um:
                self.stdout.write(f"  unmapped legacy watchlist (non-fatal): {um}")
            spot = st.get("transcript_spotcheck") or {}
            for code in ("ENTW1200", "PHYS1211", "MATH1200", "EERE2201", "EGCO3130", "EGCO3240"):
                row = spot.get(code)
                if row:
                    self.stdout.write(
                        f"  spotcheck {code} → {row.get('advising_identity_code')}: "
                        f"rows={row.get('attempt_rows_for_identity')} any_passed={row.get('any_passed_attempt')} "
                        f"history_pass={row.get('in_full_history_passed_set')}"
                    )
        if not student.latest_transcript_artifact_id:
            self.stdout.write("  (skipping v2 dry-run: no transcript artifact)")
            result.add(
                check_type="preflight_skip_projection",
                severity="warning",
                message="Skipped projection invariants: no transcript",
                student_id=student.student_id,
            )
            return
        if not plan:
            self.stdout.write("  (skipping v2 dry-run: no active plan)")
            return
        try:
            data = run_projection_engine_v2_dry(student=student, target_term=term)
        except Exception as exc:
            result.add(
                check_type="preflight_projection_error",
                severity="fail",
                message=f"Projection engine error: {exc}",
                student_id=student.student_id,
            )
            return
        audit_projection_invariants(student=student, plan=plan, data=data, result=result)
        pc = len(data.get("predicted_courses") or [])
        self.stdout.write(f"  dry-run predicted courses: {pc}")
        if verbose_single_student:
            cs_data = data.get("candidate_summary") or {}
            pe_v2 = cs_data.get("projection_engine_v2") or {}
            md = pe_v2.get("mixing_decision") or {}
            if md:
                self.stdout.write("  [projection mixing / cap]")
                self.stdout.write(f"  projection_mode: {md.get('projection_mode')}")
                self.stdout.write(f"  optimistic_level_gpa_for_mixing: {md.get('optimistic_level_gpa_for_mixing')}")
                self.stdout.write(f"  displayed_level_gpa: {md.get('displayed_level_gpa')}")
                self.stdout.write(f"  course_count_cap: {md.get('course_count_cap')}")
                self.stdout.write(f"  credit_cap: {md.get('credit_cap')}")
                self.stdout.write(
                    f"  current_level_remaining_obligations_before_projection: {md.get('current_level_remaining_obligations_before_projection')}"
                )
                preds = data.get("predicted_courses") or []
                codes_line = ", ".join((p.get("course_code") or "").strip() for p in preds if p.get("course_code"))
                self.stdout.write(f"  selected_predicted_courses: {codes_line}")
            for b in data.get("blocked_courses") or []:
                if canonicalize_advising_course_code(b.get("course_code") or "") == "UNEN3104":
                    self.stdout.write(f"  UNEN3104 blocked/deferred: {b.get('block_reason_text')}")
                    break
            pred_codes = [canonicalize_advising_course_code(p.get("course_code") or "") for p in (data.get("predicted_courses") or [])]
            for code in ("EGCO3130", "EGCO3240"):
                if code in pred_codes:
                    self.stdout.write(f"  note: {code} appears in dry-run predicted list")

    def handle(self, *args, **options):
        spec_filter = (options.get("specialization") or "").strip()
        all_plans = options.get("all_active_plans")
        all_students = options.get("all_students")
        student_id = (options.get("student_id") or "").strip()
        term = parse_term_to_projection_constant(options.get("term") or "")
        fail_on_warning = options.get("fail_on_warning")
        csv_path = (options.get("output_csv") or "").strip()
        show_profile_candidates = options.get("show_profile_candidates")

        if not all_plans and not spec_filter and not all_students and not student_id:
            self.stderr.write(
                "Specify --all-active-plans, or --specialization, and/or --all-students or --student-id.\n"
            )
            sys.exit(1)

        result = PreflightResult()
        allow_ext = DEFAULT_ALLOWED_EXTERNAL_PREREQ_CODES

        # --- Plans (DB is registrar truth) ---
        if all_plans or spec_filter:
            plan_qs = CurriculumPlan.objects.filter(active=True).order_by("specialization", "curriculum_version")
            if spec_filter:
                plan_qs = plan_qs.filter(specialization=spec_filter)
        else:
            plan_qs = CurriculumPlan.objects.none()

        plans_list = list(plan_qs.prefetch_related("plan_courses", "plan_courses__course"))
        for plan in plans_list:
            self.stdout.write(
                f"\n[PLAN] {plan.specialization} · {plan.curriculum_version} (id={plan.pk})"
            )
            audit_active_plan_integrity(plan, result=result)
            audit_prerequisites_for_plan(plan, allowed_external_prereq=allow_ext, result=result)
            audit_elective_structure(plan, result=result)
            st_plan = next(
                (
                    x
                    for x in reversed(result.plan_stats)
                    if x.get("specialization") == plan.specialization
                    and x.get("curriculum_version") == plan.curriculum_version
                    and "total_rows" in x
                ),
                None,
            )
            if st_plan:
                self.stdout.write(
                    f"  rows: {st_plan.get('total_rows')}  distinct_types: {st_plan.get('distinct_course_type_names', [])}"
                )

        # --- Students + dry-run projection (one resolved profile per student_id) ---
        students_worklist: list[tuple[AdvisingStudentProfile, ActiveAdvisingProfileResolution | None]] = []
        if all_students or student_id:
            if student_id:
                spec_for_resolve = spec_filter or None
                resolution = resolve_active_advising_profile(
                    student_id=student_id, specialization=spec_for_resolve
                )
                self._print_profile_resolution_stdout(
                    resolution, show_profile_candidates=bool(show_profile_candidates)
                )
                if resolution.status == "no_valid":
                    result.add(
                        check_type="preflight_profile_resolution_none",
                        severity="fail",
                        message=(
                            "No resolvable advising profile: need specialization, active curriculum plan, "
                            "and transcript artifact. " + (resolution.ambiguity_detail or "")
                        ),
                        student_id=student_id,
                    )
                elif resolution.status == "ambiguous":
                    result.add(
                        check_type="preflight_profile_resolution_ambiguous",
                        severity="fail",
                        message=resolution.ambiguity_detail or "Ambiguous active profiles for student_id",
                        student_id=student_id,
                    )
                else:
                    assert resolution.resolved is not None
                    self._emit_duplicate_resolution_issues(result, resolution)
                    students_worklist = [(resolution.resolved, resolution)]
            else:
                sids = sorted(
                    {
                        (s or "").strip()
                        for s in AdvisingStudentProfile.objects.values_list("student_id", flat=True)
                        if (s or "").strip()
                    }
                )
                for sid in sids:
                    resolution = resolve_active_advising_profile(
                        student_id=sid, specialization=spec_filter or None
                    )
                    if resolution.status == "no_valid":
                        result.add(
                            check_type="preflight_profile_resolution_none",
                            severity="fail",
                            message=(
                                "No resolvable advising profile for this student_id: "
                                + (resolution.ambiguity_detail or "no valid profile")
                            ),
                            student_id=sid,
                        )
                        continue
                    if resolution.status == "ambiguous":
                        result.add(
                            check_type="preflight_profile_resolution_ambiguous",
                            severity="fail",
                            message=resolution.ambiguity_detail or "Ambiguous active profiles",
                            student_id=sid,
                        )
                        continue
                    assert resolution.resolved is not None
                    self._emit_duplicate_resolution_issues(result, resolution)
                    students_worklist.append((resolution.resolved, resolution))

        for student, _resolution in students_worklist:
            self._run_student_projection_checks(
                student=student,
                term=term,
                result=result,
                verbose_single_student=bool(student_id),
            )

        # --- Summary ---
        issues = result.issues
        pf, pw, _pi = summarize_counts(issues)

        # Plan vs student issue split (heuristic: no student_id => plan)
        plan_f = sum(1 for i in issues if i.severity == "fail" and not i.student_id)
        plan_w = sum(1 for i in issues if i.severity == "warning" and not i.student_id)
        st_f = sum(1 for i in issues if i.severity == "fail" and i.student_id)
        st_w = sum(1 for i in issues if i.severity == "warning" and i.student_id)

        by_type: dict[str, list[PreflightIssue]] = defaultdict(list)
        for i in issues:
            by_type[i.check_type].append(i)

        self.stdout.write("\n" + "=" * 60)
        self.stdout.write("ADVISING PROJECTION PREFLIGHT SUMMARY\n")
        self.stdout.write("=" * 60)
        self.stdout.write("\nPlans checked:\n")
        self.stdout.write(f"  total:   {len(plans_list)}\n")
        self.stdout.write(
            f"  issues:  {plan_f} fail, {plan_w} warn (by issue row; plan-scoped issues lack student_id)\n"
        )
        self.stdout.write("\nStudents checked:\n")
        sc = len(students_worklist) if (all_students or student_id) else 0
        self.stdout.write(f"  total:   {sc}\n")
        self.stdout.write(f"  issues:  {st_f} fail, {st_w} warn\n")
        self.stdout.write("\nOverall issue rows:\n")
        self.stdout.write(f"  fail: {pf}  warn: {pw}\n")
        self.stdout.write("\nTop issues (by type):\n")
        for k in sorted(by_type.keys())[:30]:
            sample = by_type[k][0]
            self.stdout.write(f"  - {k} ({len(by_type[k])}): {sample.message[:120]}\n")

        if csv_path:
            write_csv(csv_path, issues)
            self.stdout.write(f"\nCSV written: {csv_path}\n")

        exit_fail = pf > 0 or (fail_on_warning and pw > 0)
        if exit_fail:
            sys.exit(1)
        sys.exit(0)
