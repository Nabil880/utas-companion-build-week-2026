"""Phase AI-6F: Observatory AI brief scope status (display-only, no Celery/OpenAI)."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import LeadershipScopeType, resolve_leadership_course_scope
from apps.catalog.models import Course
from apps.observatory.models import ObservatoryAnalysisRun, ObservatoryMetricSnapshot
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.observatory.services.persistence import canonical_json_hash, create_observatory_analysis_run
from apps.observatory.services.scan_ui import (
    observatory_ai_brief_status_for_scope,
    observatory_scope_needs_ai_brief_scan,
)

User = get_user_model()


def _live_hash(scope):
    snap = build_observatory_snapshot(scope)
    return canonical_json_hash(snap.to_jsonable())


class ObservatoryAIBriefStatusUnitTests(TestCase):
    """Direct ``observatory_ai_brief_status_for_scope`` rules with AI-6E cohort matching."""

    def setUp(self):
        self.su = User.objects.create_superuser("obs_ai6f_su", "obs_ai6f_su@t.invalid", "x")

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def test_missing_when_no_matching_run(self):
        scope = resolve_leadership_course_scope(self.su)
        self.assertEqual(scope.scope_type, LeadershipScopeType.GLOBAL)
        h = _live_hash(scope)
        st = observatory_ai_brief_status_for_scope(scope, live_measurement_input_hash=h, stale_days=7)
        self.assertEqual(st.status, "missing")
        self.assertEqual(st.label, "Missing")
        self.assertIn("AI brief:", st.overview_line)

    def test_ready_when_recent_completed_run(self):
        Course.objects.create(
            code="6F-G1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="E",
            unit="U",
            active=True,
        )
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        now = timezone.now()
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = now
        run.created_at = now
        run.save(update_fields=["status", "completed_at", "created_at"])

        prefetch = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
        )
        st = observatory_ai_brief_status_for_scope(
            scope,
            live_measurement_input_hash=_live_hash(scope),
            prefetched_runs=prefetch,
            stale_days=7,
        )
        self.assertEqual(st.status, "ready")
        self.assertFalse(st.is_stale)
        self.assertIn("Available", st.overview_line)

    def test_stale_when_old_completed_run(self):
        Course.objects.create(
            code="6F-GS",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Es",
            unit="Ux",
            active=True,
        )
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        old = timezone.now() - timedelta(days=12)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = old
        run.created_at = old
        run.save(update_fields=["status", "completed_at", "created_at"])
        prefetch = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
        )
        st = observatory_ai_brief_status_for_scope(
            scope,
            live_measurement_input_hash=_live_hash(scope),
            prefetched_runs=prefetch,
            stale_days=7,
        )
        self.assertEqual(st.status, "stale")
        self.assertTrue(st.is_stale)
        self.assertIn("Stale", st.overview_line)

    def test_running_when_matching_active_pipeline(self):
        Course.objects.create(
            code="6F-GRUN",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Ez",
            unit="Uz",
            active=True,
        )
        scope = resolve_leadership_course_scope(self.su)
        create_observatory_analysis_run(self.su, scope)
        prefetch = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
        )
        st = observatory_ai_brief_status_for_scope(
            scope,
            live_measurement_input_hash=_live_hash(scope),
            prefetched_runs=prefetch,
            stale_days=7,
        )
        self.assertEqual(st.status, "running")
        self.assertEqual(st.label, "Running")
        self.assertIn("Running in background", st.overview_line)

    def test_failed_latest_terminal_matching(self):
        Course.objects.create(
            code="6F-GF",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Ef",
            unit="Uf",
            active=True,
        )
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.FAILED
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])
        prefetch = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
        )
        st = observatory_ai_brief_status_for_scope(
            scope,
            live_measurement_input_hash=_live_hash(scope),
            prefetched_runs=prefetch,
            stale_days=7,
        )
        self.assertEqual(st.status, "failed")
        self.assertEqual(st.label, "Failed")

    def test_partial_latest_terminal_matching(self):
        Course.objects.create(
            code="6F-GP",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Ep",
            unit="Up",
            active=True,
        )
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.PARTIAL
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])
        prefetch = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
        )
        st = observatory_ai_brief_status_for_scope(
            scope,
            live_measurement_input_hash=_live_hash(scope),
            prefetched_runs=prefetch,
            stale_days=7,
        )
        self.assertEqual(st.status, "partial")
        self.assertEqual(st.label, "Partial")


@override_settings(OBSERVATORY_AI_BRIEF_STALE_DAYS=14)
class ObservatoryGlobalVsUnitBriefStatusRegressionTests(TestCase):
    """AI-6F + AI-6E: global completions must not classify a narrower scope as ``ready``."""

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def test_global_run_does_not_make_unit_ready(self):
        from apps.observatory.services.scope_constellation import (
            SN_BRANCH,
            SN_DEPARTMENT,
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            build_observatory_scope_constellation,
        )

        su = User.objects.create_superuser("obs_ai6f_gu", "obs_ai6f_gu@t.invalid", "x")
        Course.objects.create(
            code="6F-GUx",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="DGU",
            unit="UnitGU",
            active=True,
        )
        Course.objects.create(
            code="6F-GUz",
            title="t2",
            branch=UtasBranch.MUSCAT,
            department="DGU",
            unit="UnitGZ",
            active=True,
        )

        global_scope = resolve_leadership_course_scope(su)
        grun = create_observatory_analysis_run(su, global_scope)
        now = timezone.now()
        grun.status = ObservatoryAnalysisRun.Status.COMPLETED
        grun.completed_at = now
        grun.save(update_fields=["status", "completed_at"])

        uscope = build_observatory_scope_constellation(
            su,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "UnitGU",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "DGU",
            },
            emit_scope_redirect=False,
        ).active_scope
        self.assertEqual(str(uscope.scope_type), "UNIT")

        prefetch = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
        )
        st_global = observatory_ai_brief_status_for_scope(
            global_scope,
            live_measurement_input_hash=_live_hash(global_scope),
            prefetched_runs=prefetch,
            stale_days=14,
        )
        self.assertEqual(st_global.status, "ready")

        st_unit = observatory_ai_brief_status_for_scope(
            uscope,
            live_measurement_input_hash=_live_hash(uscope),
            prefetched_runs=prefetch,
            stale_days=14,
        )
        self.assertEqual(st_unit.status, "missing")

    def test_unit_run_does_not_make_specialization_ready(self):
        from apps.observatory.services.scope_constellation import (
            SN_BRANCH,
            SN_DEPARTMENT,
            SN_UNIT,
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            build_observatory_scope_constellation,
        )

        su = User.objects.create_superuser("obs_ai6f_sp", "obs_ai6f_sp@t.invalid", "x")
        Course.objects.create(
            code="6F-SA",
            title="ta",
            branch=UtasBranch.MUSCAT,
            department="DSP6F",
            unit="UP6F",
            specialization="Alpha6F",
            active=True,
        )
        Course.objects.create(
            code="6F-SB",
            title="tb",
            branch=UtasBranch.MUSCAT,
            department="DSP6F",
            unit="UP6F",
            specialization="Beta6F",
            active=True,
        )

        uactive = build_observatory_scope_constellation(
            su,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "UP6F",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "DSP6F",
            },
            emit_scope_redirect=False,
        ).active_scope
        urn = create_observatory_analysis_run(su, uactive)
        now = timezone.now()
        urn.status = ObservatoryAnalysisRun.Status.COMPLETED
        urn.completed_at = now
        urn.save(update_fields=["status", "completed_at"])

        spec_scope = build_observatory_scope_constellation(
            su,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "Alpha6F",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "DSP6F",
                SN_UNIT: "UP6F",
            },
            emit_scope_redirect=False,
        ).active_scope

        prefetch = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
        )
        st_spec = observatory_ai_brief_status_for_scope(
            spec_scope,
            live_measurement_input_hash=_live_hash(spec_scope),
            prefetched_runs=prefetch,
            stale_days=14,
        )
        self.assertEqual(st_spec.status, "missing")


class ObservatoryAiBriefBulkEligibilityTests(TestCase):
    """Phase AI-6G: helpers used by superuser bulk AI brief enqueue planning."""

    def test_eligible_status_strings(self):
        self.assertTrue(observatory_scope_needs_ai_brief_scan("missing"))
        self.assertTrue(observatory_scope_needs_ai_brief_scan("stale"))
        self.assertTrue(observatory_scope_needs_ai_brief_scan("failed"))
        self.assertTrue(observatory_scope_needs_ai_brief_scan("partial"))
        self.assertFalse(observatory_scope_needs_ai_brief_scan("ready"))
        self.assertFalse(observatory_scope_needs_ai_brief_scan("running"))

    def test_eligible_from_ai_brief_status_object(self):
        su = User.objects.create_superuser("obs_el_su", "obs_el_su@t.invalid", "x")
        scope = resolve_leadership_course_scope(su)
        st = observatory_ai_brief_status_for_scope(
            scope,
            live_measurement_input_hash=_live_hash(scope),
            stale_days=7,
        )
        self.assertEqual(st.status, "missing")
        self.assertTrue(observatory_scope_needs_ai_brief_scan(st))

