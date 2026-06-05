"""Phase 2E: Observatory superuser scan UI (POST start + run list + results)."""

from __future__ import annotations

from unittest import mock
from urllib.parse import parse_qs, urlparse

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import resolve_leadership_course_scope
from apps.catalog.models import Course
from apps.observatory.models import (
    ObservatoryAnalysisRun,
    ObservatoryMetricSnapshot,
    ObservatoryPillarAnalysis,
    ObservatorySynthesis,
)
from apps.observatory.services.persistence import create_observatory_analysis_run
from apps.observatory.services import scan_ui as observatory_scan_ui
from apps.observatory.services.scan_ui import (
    ACTIVE_OBSERVATORY_RUN_STATUSES,
    ObservatoryAIBriefScopeStatus,
    has_active_observatory_scan,
)
from apps.observatory.services.scope_constellation import (
    SCOPE_NODE_KEY,
    SCOPE_NODE_TYPE,
    build_observatory_scope_constellation,
)
from apps.observatory.views import (
    OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS,
    OBSERVATORY_OVERVIEW_POST_ACTION_SCAN_ACTIVE_SCOPE,
)
from apps.workflows.models import AuditLog

User = get_user_model()

_PILLAR_BODY = {
    "executive_summary": "Exec summary text.",
    "strengths": ["S1"],
    "weak_areas": ["W1"],
    "bottlenecks": ["B1"],
    "evidence_gaps": ["E1"],
    "recommended_actions": ["R1"],
    "risk_level": "moderate",
    "confidence_level": "moderate",
    "source_metrics_used": ["m1"],
    "limitations": ["L1"],
    "generated_by": "gpt-4o-mini",
    "generated_at": "2026-01-01T00:00:00+00:00",
}

_SYNTH_BODY = {
    "overall_interpretation": "Overall interp.",
    "strongest_pillar": "teaching_learning",
    "weakest_pillar": "research_knowledge",
    "biggest_bottleneck": "B1",
    "leadership_priorities": ["P1"],
    "short_term_actions": ["A1"],
    "medium_term_actions": ["A2"],
    "evidence_gaps": ["G1"],
    "risk_level": "moderate",
    "confidence_level": "moderate",
    "coverage_warning": None,
    "generated_by": "gpt-4o-mini",
    "generated_at": "2026-01-01T00:00:00+00:00",
}


@override_settings(OPENAI_API_KEY="sk-test-scan-ui")
class ObservatoryScanUiSuperuserTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser("obs_scan_su", "obs_scan_su@t.invalid", "x")
        self.client = Client()
        self.client.force_login(self.su)
        self.url = reverse("observatory:overview")

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def test_superuser_sees_run_scan_button_when_idle(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Run Observatory Scan", html=True)

    def test_get_does_not_create_run(self):
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_post_with_key_creates_run_and_enqueues(self, mock_delay):
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(self.url, {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        run = ObservatoryAnalysisRun.objects.order_by("-pk").first()
        self.assertIsNotNone(run)
        mock_delay.assert_called_once_with(run.pk)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_post_valid_branch_scope_preserves_safe_redirect_query(self, mock_delay):
        Course.objects.create(
            code="SCAN-BR-1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="CE",
            active=True,
        )
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            f"{self.url}?scope_node_type=BRANCH&scope_node_key={UtasBranch.MUSCAT}",
            {},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        mock_delay.assert_called_once()
        loc = r.headers["Location"]
        qs = parse_qs(urlparse(loc).query)
        self.assertEqual(qs.get("scope_node_type", [""])[0], "BRANCH")
        self.assertEqual(qs.get("scope_node_key", [""])[0], UtasBranch.MUSCAT)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_post_malformed_scope_redirect_strips_bad_query(self, mock_delay):
        Course.objects.create(
            code="SCAN-MAL-1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="CE",
            active=True,
        )
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(f"{self.url}?scope_node_type=BRANCH", {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        mock_delay.assert_called_once()
        loc = r.headers["Location"]
        self.assertEqual(parse_qs(urlparse(loc).query), {})

    @override_settings(OPENAI_API_KEY="")
    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_post_without_openai_key_does_not_create_run(self, mock_delay):
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(self.url, {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0)
        mock_delay.assert_not_called()
        r2 = self.client.get(self.url)
        self.assertContains(r2, "OpenAI API key is not configured", html=False)

    @override_settings(OPENAI_API_KEY="")
    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_post_without_openai_key_malformed_scope_redirect_sanitized(self, mock_delay):
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(f"{self.url}?scope_node_type=BRANCH", {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0)
        mock_delay.assert_not_called()
        self.assertEqual(parse_qs(urlparse(r.headers["Location"]).query), {})

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_active_global_run_does_not_block_branch_scope_scan_start(self, mock_delay):
        Course.objects.create(
            code="SCAN-PAR-BR",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="EngPAR",
            unit="PARU",
            active=True,
        )
        scope = resolve_leadership_course_scope(self.su)
        create_observatory_analysis_run(self.su, scope)
        self.assertTrue(
            ObservatoryAnalysisRun.objects.filter(status__in=ACTIVE_OBSERVATORY_RUN_STATUSES).exists()
        )
        n1 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            f"{self.url}?scope_node_type=BRANCH&scope_node_key={UtasBranch.MUSCAT}",
            {},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n1 + 1)
        mock_delay.assert_called_once()

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_active_run_prevents_second_start(self, mock_delay):
        scope = resolve_leadership_course_scope(self.su)
        create_observatory_analysis_run(self.su, scope)
        self.assertTrue(
            ObservatoryAnalysisRun.objects.filter(status__in=ACTIVE_OBSERVATORY_RUN_STATUSES).exists()
        )
        self.assertTrue(has_active_observatory_scan())
        n1 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(self.url, {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n1)
        self.assertEqual(mock_delay.call_count, 0)
        r2 = self.client.get(self.url)
        self.assertContains(r2, "already in progress", html=False)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_active_run_duplicate_post_malformed_scope_redirect_sanitized(self, mock_delay):
        Course.objects.create(
            code="SCAN-DUP-1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="CE",
            active=True,
        )
        scope = resolve_leadership_course_scope(self.su)
        create_observatory_analysis_run(self.su, scope)
        n1 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(f"{self.url}?scope_node_type=BRANCH", {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n1)
        mock_delay.assert_not_called()
        self.assertEqual(parse_qs(urlparse(r.headers["Location"]).query), {})

    def test_scan_panel_renders_after_run_started(self):
        scope = resolve_leadership_course_scope(self.su)
        create_observatory_analysis_run(self.su, scope)
        r = self.client.get(self.url)
        self.assertContains(r, "Observatory AI scan", html=True)
        self.assertContains(r, "Refresh page", html=True)

    def test_completed_run_shows_ai_cards(self):
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = run.created_at
        run.save(update_fields=["status", "completed_at"])
        for pa in run.pillar_analyses.all():
            pa.status = ObservatoryPillarAnalysis.Status.COMPLETED
            pa.output_json = dict(_PILLAR_BODY)
            pa.model_used = "gpt-4o-mini"
            pa.save(update_fields=["status", "output_json", "model_used"])
        syn = run.synthesis
        syn.status = ObservatorySynthesis.Status.COMPLETED
        syn.output_json = dict(_SYNTH_BODY)
        syn.model_used = "gpt-4o-mini"
        syn.save(update_fields=["status", "output_json", "model_used"])

        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Executive Intelligence Brief", html=True)
        self.assertNotContains(r, "Latest scan - AI results", html=False)
        self.assertContains(r, "Executive Intelligence Brief", html=True)
        self.assertContains(r, "Full AI Pillar Intelligence", html=True)
        self.assertNotContains(r, "Leadership Intelligence Brief", html=True)
        self.assertContains(r, "observatory-executive-brief", html=False)
        self.assertContains(r, "observatory-risk--medium", html=False)
        self.assertContains(r, "observatory-confidence--medium", html=False)
        self.assertContains(r, "Exec summary text.", html=True)
        self.assertContains(r, "Overall interp.", html=True)
        self.assertContains(r, "observatory-shell--ai-insights", html=False)
        self.assertContains(r, "AI insight", html=False)
        self.assertContains(r, "Live pillar metrics", html=False)
        self.assertContains(r, 'href="#pillar-teaching_learning"', html=False)

    def test_completed_run_coverage_warning_renders(self):
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = run.created_at
        run.save(update_fields=["status", "completed_at"])
        for pa in run.pillar_analyses.all():
            pa.status = ObservatoryPillarAnalysis.Status.COMPLETED
            pa.output_json = dict(_PILLAR_BODY)
            pa.save(update_fields=["status", "output_json"])
        syn = run.synthesis
        syn.status = ObservatorySynthesis.Status.COMPLETED
        body = dict(_SYNTH_BODY)
        body["coverage_warning"] = "Thin evidence in two pillars."
        syn.output_json = body
        syn.save(update_fields=["status", "output_json"])

        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Thin evidence in two pillars.", html=False)

    def test_completed_run_empty_pillar_output_json_renders(self):
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = run.created_at
        run.save(update_fields=["status", "completed_at"])
        first = True
        for pa in run.pillar_analyses.all():
            pa.status = ObservatoryPillarAnalysis.Status.COMPLETED
            pa.output_json = {} if first else dict(_PILLAR_BODY)
            first = False
            pa.save(update_fields=["status", "output_json"])
        syn = run.synthesis
        syn.status = ObservatorySynthesis.Status.COMPLETED
        syn.output_json = dict(_SYNTH_BODY)
        syn.save(update_fields=["status", "output_json"])

        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Executive Intelligence Brief", html=True)
        self.assertContains(r, "No executive summary in stored output.", html=False)

    def test_failed_run_renders_safely(self):
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.FAILED
        run.overall_error = "Pipeline exploded for testing."
        run.completed_at = run.created_at
        run.save(update_fields=["status", "overall_error", "completed_at"])
        pas = list(run.pillar_analyses.all()[:2])
        if pas:
            pas[0].status = ObservatoryPillarAnalysis.Status.COMPLETED
            pas[0].output_json = dict(_PILLAR_BODY)
            pas[0].save(update_fields=["status", "output_json"])
            pas[1].status = ObservatoryPillarAnalysis.Status.FAILED
            pas[1].error_message = "Pillar boom"
            pas[1].save(update_fields=["status", "error_message"])

        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Latest scan for", html=False)
        self.assertContains(r, "Analysis did not complete fully.", html=False)
        self.assertContains(r, "Pipeline exploded for testing.", html=False)


@override_settings(OPENAI_API_KEY="sk-test-scan-ui")
class ObservatoryScanUiLeadershipOverviewTests(TestCase):
    def setUp(self):
        self.url = reverse("observatory:overview")
        from apps.accounts.models import Role, StaffProfile
        from apps.catalog.models import Course

        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "HOU"})
        self.hou = User.objects.create_user("obs_scan_hou2", "obs_scan_hou2@t.invalid", "pw")
        StaffProfile.objects.create(
            user=self.hou,
            name="HoU",
            email=self.hou.email,
            branch="Muscat",
            department="D",
            unit="U",
            role=role_hou,
        )
        Course.objects.create(
            code="SCAN-HOU-2",
            title="c",
            unit="U",
            branch="Muscat",
            department="D",
            active=True,
        )

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def test_hou_overview_shows_scan_controls_without_coverage_when_no_children(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Observatory AI scan", html=True)
        self.assertContains(r, "Run Observatory Scan", html=True)
        self.assertContains(r, "leadership AI brief", html=False)
        self.assertNotContains(r, "AI brief coverage manager", html=True)
        self.assertNotContains(r, "Visible scope AI brief status", html=True)
        self.assertNotContains(r, "Queue scans for visible scopes needing attention", html=False)
        self.assertNotContains(r, "Starting new Observatory scans is limited to platform superusers", html=False)
        self.assertNotContains(r, "OpenAI API key is not configured for Observatory scans", html=False)
        self.assertContains(r, "observatory-scope-constellation--hero", html=False)
        self.assertContains(r, "Evidence coverage", html=True)
        self.assertContains(r, "Confidence", html=True)

    def test_hou_post_bulk_ai_brief_action_allowed_at_unit_home(self):
        from apps.observatory.views import OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS

        c = Client()
        c.force_login(self.hou)
        r = c.post(
            self.url,
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)

    def test_hou_post_bulk_may_create_noop_audit_when_no_child_scopes(self):
        from apps.observatory.views import OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS

        n0 = AuditLog.objects.filter(action__startswith="OBSERVATORY_BULK_SCAN").count()
        c = Client()
        c.force_login(self.hou)
        c.post(
            self.url,
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertGreaterEqual(
            AuditLog.objects.filter(action__startswith="OBSERVATORY_BULK_SCAN").count(),
            n0,
        )

    def test_hou_get_scan_status_ok_with_scan_controls(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("observatory:scan_status"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-status-panel", html=False)
        self.assertContains(r, "Observatory AI scan", html=True)

    def test_hou_sees_completed_intel_without_scan_control_card(self):
        su = User.objects.create_superuser("obs_hou_intel_su", "obs_hou_intel_su@t.invalid", "x")
        scope = resolve_leadership_course_scope(self.hou)
        run = create_observatory_analysis_run(su, scope)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = run.created_at
        run.save(update_fields=["status", "completed_at"])
        for pa in run.pillar_analyses.all():
            pa.status = ObservatoryPillarAnalysis.Status.COMPLETED
            pa.output_json = dict(_PILLAR_BODY)
            pa.model_used = "gpt-4o-mini"
            pa.save(update_fields=["status", "output_json", "model_used"])
        syn = run.synthesis
        syn.status = ObservatorySynthesis.Status.COMPLETED
        syn.output_json = dict(_SYNTH_BODY)
        syn.model_used = "gpt-4o-mini"
        syn.save(update_fields=["status", "output_json", "model_used"])

        c = Client()
        c.force_login(self.hou)
        r = c.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Observatory AI scan", html=True)
        self.assertContains(r, "Executive Intelligence Brief", html=True)


class ObservatoryScanUiAccessTests(TestCase):
    def test_non_superuser_forbidden(self):
        staff = User.objects.create_user("obs_scan_st", "obs_scan_st@t.invalid", "pw")
        c = Client()
        c.force_login(staff)
        r = c.post(reverse("observatory:overview"), {})
        self.assertEqual(r.status_code, 403)

    def test_non_superuser_post_forbidden_even_with_scope_query(self):
        staff = User.objects.create_user("obs_scan_stq", "obs_scan_stq@t.invalid", "pw")
        c = Client()
        c.force_login(staff)
        r = c.post(
            f"{reverse('observatory:overview')}?scope_node_type=BRANCH&scope_node_key=Muscat",
            {},
        )
        self.assertEqual(r.status_code, 403)

    def test_scan_status_forbidden_non_superuser(self):
        staff = User.objects.create_user("obs_scan_st2", "obs_scan_st2@t.invalid", "pw")
        c = Client()
        c.force_login(staff)
        r = c.get(reverse("observatory:scan_status"))
        self.assertEqual(r.status_code, 403)

    def test_scan_status_requires_login(self):
        r = Client().get(reverse("observatory:scan_status"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/accounts/login", r.url)


@override_settings(OPENAI_API_KEY="sk-test-scan-ui")
class ObservatoryScanStatusEndpointTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser("obs_ss_su", "obs_ss_su@t.invalid", "x")
        self.client.force_login(self.su)
        self.status_url = reverse("observatory:scan_status")

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def test_scan_status_get_ok_fragment(self):
        r = self.client.get(self.status_url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-status-panel", html=False)
        self.assertContains(r, "Observatory AI scan", html=True)

    def test_scan_status_malformed_scope_get_still_200_no_redirect(self):
        r = self.client.get(self.status_url, {"scope_node_type": "BRANCH"})
        self.assertEqual(r.status_code, 200)

    def test_scan_status_get_does_not_create_run(self):
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.get(self.status_url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0)

    def test_active_run_overview_shows_live_scan_markers(self):
        scope = resolve_leadership_course_scope(self.su)
        create_observatory_analysis_run(self.su, scope)
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'data-observatory-live="polling"', html=False)
        self.assertContains(r, "observatory-satellite", html=False)
        self.assertContains(r, "AI Observatory scan in progress", html=False)

    def test_completed_latest_run_overview_no_scan_active_shell(self):
        scope = resolve_leadership_course_scope(self.su)
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = run.created_at
        run.save(update_fields=["status", "completed_at"])
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'data-observatory-live="polling"', html=False)


@override_settings(OPENAI_API_KEY="sk-test-scan-ui")
class ObservatoryScanUiPhase6AScopeIntelTests(TestCase):
    """Phase 6A: latest AI intelligence is selected for the active Observatory scope."""

    def setUp(self):
        self.url = reverse("observatory:overview")
        self.su = User.objects.create_superuser("obs_6a_su", "obs_6a_su@t.invalid", "x")
        self.client = Client()
        self.client.force_login(self.su)

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def _course(
        self,
        code: str,
        *,
        branch: str = UtasBranch.MUSCAT,
        department: str,
        unit: str,
        specialization: str = "",
    ):
        return Course.objects.create(
            code=code,
            title=f"t {code}",
            branch=branch,
            department=department,
            unit=unit,
            specialization=specialization,
            active=True,
        )

    def _complete_run(self, run, *, interpretation: str):
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = run.created_at
        run.save(update_fields=["status", "completed_at"])
        for pa in run.pillar_analyses.all():
            pa.status = ObservatoryPillarAnalysis.Status.COMPLETED
            pa.output_json = dict(_PILLAR_BODY)
            pa.save(update_fields=["status", "output_json"])
        syn = run.synthesis
        syn.status = ObservatorySynthesis.Status.COMPLETED
        body = dict(_SYNTH_BODY)
        body["overall_interpretation"] = interpretation
        syn.output_json = body
        syn.save(update_fields=["status", "output_json"])

    def test_branch_overview_ignores_global_completed_intel(self):
        from apps.observatory.services.scope_constellation import (
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            build_observatory_scope_constellation,
        )

        self._course("6A-G1", department="Eng", unit="CE")
        gscope = build_observatory_scope_constellation(self.su, {}, emit_scope_redirect=False).active_scope
        grun = create_observatory_analysis_run(self.su, gscope)
        self._complete_run(grun, interpretation="6A_MARKER_GLOBAL_INTEL_ONLY")

        bscope = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        ).active_scope
        self.assertEqual(str(bscope.scope_type), "BRANCH")

        r = self.client.get(
            self.url,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
        )
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "6A_MARKER_GLOBAL_INTEL_ONLY", html=False)
        self.assertContains(r, "No AI leadership brief has been generated for this scope yet.", html=False)

    def test_branch_overview_shows_latest_branch_intel_not_global(self):
        from apps.observatory.services.scope_constellation import (
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            build_observatory_scope_constellation,
        )

        self._course("6A-B1", department="Eng", unit="CE")
        gscope = build_observatory_scope_constellation(self.su, {}, emit_scope_redirect=False).active_scope
        grun = create_observatory_analysis_run(self.su, gscope)
        self._complete_run(grun, interpretation="6A_GLOBAL_FOR_ORDERING")

        bscope = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        ).active_scope
        brun = create_observatory_analysis_run(self.su, bscope)
        self._complete_run(brun, interpretation="6A_BRANCH_INTEL_UNIQUE")

        r = self.client.get(
            self.url,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "6A_BRANCH_INTEL_UNIQUE", html=False)
        self.assertNotContains(r, "6A_GLOBAL_FOR_ORDERING", html=False)

    def test_hou_does_not_see_global_completed_intel_at_unit_home(self):
        from apps.accounts.models import Role, StaffProfile
        from apps.observatory.services.scope_constellation import build_observatory_scope_constellation

        self._course("6A-HOU1", department="Dept6A", unit="Unit6A")
        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "HOU"})
        hou = User.objects.create_user("obs_6a_hou", "obs_6a_hou@t.invalid", "pw")
        StaffProfile.objects.create(
            user=hou,
            name="HoU6A",
            email=hou.email,
            branch=UtasBranch.MUSCAT,
            department="Dept6A",
            unit="Unit6A",
            role=role_hou,
        )

        gscope = build_observatory_scope_constellation(self.su, {}, emit_scope_redirect=False).active_scope
        grun = create_observatory_analysis_run(self.su, gscope)
        self._complete_run(grun, interpretation="6A_HOU_SHOULD_NOT_SEE_GLOBAL")

        c = Client()
        c.force_login(hou)
        r = c.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "6A_HOU_SHOULD_NOT_SEE_GLOBAL", html=False)
        self.assertContains(r, "No AI leadership brief has been generated for this scope yet.", html=False)
        self.assertNotContains(r, "A completed AI brief exists for another scope", html=False)

    def test_global_overview_shows_global_intel_after_completed_scan(self):
        from apps.observatory.services.scope_constellation import build_observatory_scope_constellation

        self._course("6E-GV1", department="GVD", unit="GVU")
        gscope = build_observatory_scope_constellation(self.su, {}, emit_scope_redirect=False).active_scope
        self.assertEqual(str(gscope.scope_type), "GLOBAL")
        run = create_observatory_analysis_run(self.su, gscope)
        self._complete_run(run, interpretation="6E_MARKER_GLOBAL_INTEL_SHOWN")

        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "6E_MARKER_GLOBAL_INTEL_SHOWN", html=False)

    def test_unit_mini_dwarf_scope_selects_matching_completed_run(self):
        from apps.observatory.services.scope_constellation import (
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            SN_BRANCH,
            SN_DEPARTMENT,
            build_observatory_scope_constellation,
        )

        self._course("6A-UA", department="D6", unit="UnitA")
        self._course("6A-UB", department="D6", unit="UnitB")
        sa = build_observatory_scope_constellation(
            self.su,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "UnitA",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "D6",
            },
            emit_scope_redirect=False,
        ).active_scope
        run_a = create_observatory_analysis_run(self.su, sa)
        self._complete_run(run_a, interpretation="6A_UNIT_A_MARKER")

        sb = build_observatory_scope_constellation(
            self.su,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "UnitB",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "D6",
            },
            emit_scope_redirect=False,
        ).active_scope
        run_b = create_observatory_analysis_run(self.su, sb)
        self._complete_run(run_b, interpretation="6A_UNIT_B_MARKER")

        r = self.client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "UnitA",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "D6",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "6A_UNIT_A_MARKER", html=False)
        self.assertNotContains(r, "6A_UNIT_B_MARKER", html=False)

    def test_branch_overview_superuser_sees_other_scope_hint_when_only_global_intel(self):
        from apps.observatory.services.scope_constellation import (
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            build_observatory_scope_constellation,
        )

        self._course("6E-BH1", department="EngBH", unit="BH")
        gscope = build_observatory_scope_constellation(self.su, {}, emit_scope_redirect=False).active_scope
        grun = create_observatory_analysis_run(self.su, gscope)
        self._complete_run(grun, interpretation="6E_GLOBAL_ONLY_MARKER")

        r = self.client.get(
            self.url,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
        )
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "6E_GLOBAL_ONLY_MARKER", html=False)
        self.assertContains(r, "No AI leadership brief has been generated for this scope yet.", html=False)
        self.assertContains(r, "A completed AI brief exists for another scope, but it is not shown here.", html=False)

    def test_specialization_overview_excludes_completed_unit_intel(self):
        from apps.observatory.services.scope_constellation import (
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            SN_BRANCH,
            SN_DEPARTMENT,
            SN_UNIT,
            build_observatory_scope_constellation,
        )

        self._course("6E-S1", department="DSP6", unit="UP6", specialization="SpecAlpha")
        self._course("6E-S2", department="DSP6", unit="UP6", specialization="SpecBeta")

        qs_unit = build_observatory_scope_constellation(
            self.su,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "UP6",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "DSP6",
            },
            emit_scope_redirect=False,
        ).active_scope
        self.assertEqual(str(qs_unit.scope_type), "UNIT")
        run_u = create_observatory_analysis_run(self.su, qs_unit)
        self._complete_run(run_u, interpretation="6E_UNIT_UP6_INTEL")

        r = self.client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "SpecAlpha",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "DSP6",
                SN_UNIT: "UP6",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "6E_UNIT_UP6_INTEL", html=False)
        self.assertContains(r, "No AI leadership brief has been generated for this scope yet.", html=False)

    def test_specialization_overview_shows_matching_specialization_intel(self):
        from apps.observatory.services.scope_constellation import (
            SCOPE_NODE_KEY,
            SCOPE_NODE_TYPE,
            SN_BRANCH,
            SN_DEPARTMENT,
            SN_UNIT,
            build_observatory_scope_constellation,
        )

        self._course("6E-SA1", department="DSP7", unit="UP7", specialization="SpecGamma")
        self._course("6E-SA2", department="DSP7", unit="UP7", specialization="SpecDelta")

        qs_spec = build_observatory_scope_constellation(
            self.su,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "SpecGamma",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "DSP7",
                SN_UNIT: "UP7",
            },
            emit_scope_redirect=False,
        ).active_scope
        self.assertEqual(str(qs_spec.scope_type), "SPECIALIZATION")
        run_s = create_observatory_analysis_run(self.su, qs_spec)
        self._complete_run(run_s, interpretation="6E_SPEC_GAMMA_INTEL")

        r = self.client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "SpecGamma",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "DSP7",
                SN_UNIT: "UP7",
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "6E_SPEC_GAMMA_INTEL", html=False)

    def test_branch_constellation_mini_dwarfs_show_ai_brief_badge(self):
        from apps.observatory.services.scope_constellation import SCOPE_NODE_KEY, SCOPE_NODE_TYPE

        self._course("6F-MBD1", department="DMB", unit="UMB")
        r = self.client.get(
            self.url,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-mini-dwarf__ai-brief", html=False)
        self.assertContains(r, "observatory-ai-status", html=False)


@override_settings(OPENAI_API_KEY="sk-test-scan-ui")
class ObservatoryAiBriefBulkQueueTests(TestCase):
    """Phase AI-6G: superuser bulk enqueue for visible constellation children."""

    def setUp(self):
        self.su = User.objects.create_superuser("obs_bulk_su", "obs_bulk_su@t.invalid", "x")
        self.client = Client()
        self.client.force_login(self.su)
        self.url = reverse("observatory:overview")

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def _branch_overview_url(self) -> str:
        return f"{self.url}?scope_node_type=BRANCH&scope_node_key={UtasBranch.MUSCAT}"

    def _seed_branch_departments(self, n: int, *, code_prefix: str = "BLK") -> None:
        for i in range(n):
            Course.objects.create(
                code=f"{code_prefix}-{i:03d}",
                title="t",
                branch=UtasBranch.MUSCAT,
                department=f"DEP-{code_prefix}-{i:03d}",
                unit=f"U-{code_prefix}-{i:03d}",
                active=True,
            )

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_queues_visible_children_missing(self, mock_delay):
        self._seed_branch_departments(3)
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 3)
        self.assertEqual(mock_delay.call_count, 3)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_audit_duplicate_active_skip_counts_and_second_child_queues(self, mock_delay):
        """Eligible AI brief status + active cohort run ⇒ duplicate-active bucket (not queued there)."""
        self._seed_branch_departments(2)
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        dup_scope = constellation.minis[0].scope
        create_observatory_analysis_run(self.su, dup_scope)

        real_status = observatory_scan_ui.observatory_ai_brief_status_for_scope

        def _partial_first(scope, **kwargs):
            if (getattr(scope, "department", None) or "").strip() == "DEP-BLK-000":
                return ObservatoryAIBriefScopeStatus(
                    status="partial",
                    label="Partial",
                    completed_at=timezone.now(),
                    created_at=timezone.now(),
                    run_id=99,
                    is_stale=False,
                    age_days=1,
                    message="Synthetic partial for duplicate-active audit test.",
                    overview_line="AI brief: Latest run incomplete",
                    css_modifier="partial",
                )
            return real_status(scope, **kwargs)

        n_started_before = AuditLog.objects.filter(action="OBSERVATORY_SCAN_STARTED").count()
        with mock.patch.object(
            observatory_scan_ui,
            "observatory_ai_brief_status_for_scope",
            side_effect=_partial_first,
        ):
            r = self.client.post(
                self._branch_overview_url(),
                {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
            )

        self.assertEqual(r.status_code, 302)
        self.assertEqual(mock_delay.call_count, 1)
        bulk = AuditLog.objects.get(action="OBSERVATORY_BULK_SCAN_QUEUED")
        self.assertEqual(bulk.after["skipped_duplicate_active_count"], 1)
        self.assertEqual(bulk.after["skipped_running_count"], 0)
        self.assertEqual(bulk.after["queued_count"], 1)
        self.assertEqual(bulk.after["eligible_count"], 1)
        self.assertEqual(bulk.after["skipped_limit_count"], 0)
        self.assertEqual(
            AuditLog.objects.filter(action="OBSERVATORY_SCAN_STARTED").count(),
            n_started_before + 1,
        )

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_writes_queued_audit_and_scan_started_rows(self, mock_delay):
        self._seed_branch_departments(3)
        n_started_before = AuditLog.objects.filter(action="OBSERVATORY_SCAN_STARTED").count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(AuditLog.objects.filter(action="OBSERVATORY_BULK_SCAN_QUEUED").count(), 1)
        bulk = AuditLog.objects.get(action="OBSERVATORY_BULK_SCAN_QUEUED")
        self.assertEqual(bulk.after["queued_count"], 3)
        self.assertEqual(len(bulk.after["queued_run_ids"]), 3)
        self.assertEqual(len(bulk.after["queued_scope_labels"]), 3)
        self.assertEqual(bulk.after.get("skipped_duplicate_active_count"), 0)
        self.assertEqual(
            AuditLog.objects.filter(action="OBSERVATORY_SCAN_STARTED").count(),
            n_started_before + 3,
        )

    @override_settings(OPENAI_API_KEY="")
    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_openai_missing_writes_blocked_audit(self, mock_delay):
        self._seed_branch_departments(1)
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        blocked = AuditLog.objects.get(action="OBSERVATORY_BULK_SCAN_BLOCKED")
        self.assertEqual(blocked.after.get("reason"), "openai_key_missing")
        self.assertEqual(blocked.after.get("skipped_duplicate_active_count"), 0)
        mock_delay.assert_not_called()

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_success_flash_message(self, mock_delay):
        self._seed_branch_departments(2)
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Queued 2 Observatory AI brief scans.", html=False)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_skips_ready_child(self, mock_delay):
        self._seed_branch_departments(2)
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        ready_scope = constellation.minis[0].scope
        run = create_observatory_analysis_run(self.su, ready_scope)
        now = timezone.now()
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = now
        run.save(update_fields=["status", "completed_at"])

        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        self.assertEqual(mock_delay.call_count, 1)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_skips_running_child(self, mock_delay):
        self._seed_branch_departments(2)
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        create_observatory_analysis_run(self.su, constellation.minis[0].scope)

        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        self.assertEqual(mock_delay.call_count, 1)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_includes_stale_child(self, mock_delay):
        self._seed_branch_departments(2)
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        stale_scope = constellation.minis[0].scope
        run = create_observatory_analysis_run(self.su, stale_scope)
        past = timezone.now() - timedelta(days=30)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = past
        run.created_at = past
        run.save(update_fields=["status", "completed_at", "created_at"])

        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 2)
        self.assertEqual(mock_delay.call_count, 2)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_includes_failed_child(self, mock_delay):
        self._seed_branch_departments(2)
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        failed_scope = constellation.minis[0].scope
        run = create_observatory_analysis_run(self.su, failed_scope)
        run.status = ObservatoryAnalysisRun.Status.FAILED
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])

        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 2)
        self.assertEqual(mock_delay.call_count, 2)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_includes_partial_child(self, mock_delay):
        self._seed_branch_departments(2)
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        partial_scope = constellation.minis[0].scope
        run = create_observatory_analysis_run(self.su, partial_scope)
        run.status = ObservatoryAnalysisRun.Status.PARTIAL
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])

        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 2)
        self.assertEqual(mock_delay.call_count, 2)

    @override_settings(OBSERVATORY_BULK_SCAN_LIMIT=3)
    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_respects_bulk_scan_limit(self, mock_delay):
        self._seed_branch_departments(8)
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 3)
        self.assertEqual(mock_delay.call_count, 3)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_get_scope_params_override_post_branch_key(self, mock_delay):
        """GET wins for merged scope params — POST cannot swap branch via hidden fields."""
        self._seed_branch_departments(2, code_prefix="QQQ")
        url = f"{self.url}?scope_node_type=BRANCH&scope_node_key={UtasBranch.MUSCAT}"
        r = self.client.post(
            url,
            {
                "observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS,
                "scope_node_type": "BRANCH",
                "scope_node_key": UtasBranch.SALALAH,
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(mock_delay.call_count, 2)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_post_scan_active_scope_explicit_action(self, mock_delay):
        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self.url,
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_SCAN_ACTIVE_SCOPE},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        mock_delay.assert_called_once()

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_bulk_post_no_eligible_shows_message_and_skips_delay(self, mock_delay):
        self._seed_branch_departments(1)
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        only_scope = constellation.minis[0].scope
        run = create_observatory_analysis_run(self.su, only_scope)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])

        n0 = ObservatoryAnalysisRun.objects.count()
        r = self.client.post(
            self._branch_overview_url(),
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0)
        mock_delay.assert_not_called()
        self.assertContains(r, "No visible scopes need a new AI brief.", html=False)
        self.assertEqual(AuditLog.objects.filter(action="OBSERVATORY_BULK_SCAN_NOOP").count(), 1)
        noop = AuditLog.objects.get(action="OBSERVATORY_BULK_SCAN_NOOP")
        self.assertEqual(noop.after.get("reason"), "no_visible_scopes_need_ai_brief")
        self.assertEqual(noop.after.get("eligible_count"), 0)
        self.assertEqual(noop.after.get("skipped_duplicate_active_count"), 0)


@override_settings(OPENAI_API_KEY="sk-test-scan-ui")
class ObservatoryAiBriefVisibleScopeUiTests(TestCase):
    """Phase AI-6I: superuser-only visible-child AI brief status in coverage manager."""

    def setUp(self):
        self.su = User.objects.create_superuser("obs_vis_su", "obs_vis_su@t.invalid", "x")
        self.client = Client()
        self.client.force_login(self.su)
        self.url = reverse("observatory:overview")

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def _branch_url(self) -> str:
        return f"{self.url}?scope_node_type=BRANCH&scope_node_key={UtasBranch.MUSCAT}"

    def _seed_one_department(self) -> None:
        Course.objects.create(
            code="VIS-001",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="DEP-VIS-000",
            unit="U-VIS-000",
            active=True,
        )

    def test_superuser_branch_shows_visible_scope_heading_and_missing(self):
        self._seed_one_department()
        r = self.client.get(self._branch_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Visible scope AI brief status", html=True)
        self.assertContains(r, "observatory-ai-status--missing", html=False)
        self.assertContains(r, "No AI brief has been generated for this scope yet.", html=False)

    def test_superuser_branch_visible_ready_shows_ready(self):
        self._seed_one_department()
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        scope = constellation.minis[0].scope
        run = create_observatory_analysis_run(self.su, scope)
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])

        r = self.client.get(self._branch_url())
        self.assertContains(r, "observatory-ai-status--ready", html=False)
        self.assertContains(r, "AI brief available for this scope.", html=False)
        self.assertContains(r, "Last generated", html=False)

    def test_superuser_branch_visible_running_shows_running(self):
        self._seed_one_department()
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        create_observatory_analysis_run(self.su, constellation.minis[0].scope)

        r = self.client.get(self._branch_url())
        self.assertContains(r, "observatory-ai-status--running", html=False)
        self.assertContains(r, "AI brief is being generated for this scope.", html=False)

    def test_superuser_branch_visible_failed_shows_failed(self):
        self._seed_one_department()
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        run = create_observatory_analysis_run(self.su, constellation.minis[0].scope)
        run.status = ObservatoryAnalysisRun.Status.FAILED
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])

        r = self.client.get(self._branch_url())
        self.assertContains(r, "observatory-ai-status--failed", html=False)
        self.assertContains(r, "Latest AI brief attempt failed.", html=False)

    def test_superuser_branch_visible_partial_shows_partial(self):
        self._seed_one_department()
        constellation = build_observatory_scope_constellation(
            self.su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        run = create_observatory_analysis_run(self.su, constellation.minis[0].scope)
        run.status = ObservatoryAnalysisRun.Status.PARTIAL
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])

        r = self.client.get(self._branch_url())
        self.assertContains(r, "observatory-ai-status--partial", html=False)
        self.assertContains(r, "Latest AI brief is incomplete.", html=False)


@override_settings(OPENAI_API_KEY="sk-test-scan-ui")
class ObservatoryScanUiLeadershipDailyLimitTests(TestCase):
    """Phase AI-8F: scoped leadership scan + once-per-day cohort limit + coverage manager."""

    @classmethod
    def setUpTestData(cls):
        from apps.accounts.models import Role, StaffProfile

        cls.role_pc = Role.objects.get_or_create(key="PROGRAM_COORDINATOR", defaults={"name": "PC"})[0]
        cls.role_hou = Role.objects.get_or_create(key="HOU", defaults={"name": "HOU"})[0]
        cls.role_hod = Role.objects.get_or_create(key="HOD", defaults={"name": "HOD"})[0]
        cls.role_avc = Role.objects.get_or_create(key="AVC", defaults={"name": "AVC"})[0]
        cls.role_vc = Role.objects.get_or_create(key="VC", defaults={"name": "VC"})[0]

    def setUp(self):
        self.url = reverse("observatory:overview")
        self.scan_status_url = reverse("observatory:scan_status")

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def _pc(self, username: str, *, spec: str = "Computer Engineering"):
        from apps.accounts.models import StaffProfile

        u = User.objects.create_user(username, f"{username}@t.invalid", "pw")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization=spec,
            role=self.role_pc,
        )
        return u

    def _hou(self, username: str, *, unit: str = "CE Unit"):
        from apps.accounts.models import StaffProfile

        u = User.objects.create_user(username, f"{username}@t.invalid", "pw")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit=unit,
            role=self.role_hou,
        )
        return u

    def _hod(self, username: str, *, department: str = "Engineering"):
        from apps.accounts.models import StaffProfile

        u = User.objects.create_user(username, f"{username}@t.invalid", "pw")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department=department,
            unit="",
            role=self.role_hod,
        )
        return u

    def _avc(self, username: str):
        from apps.accounts.models import StaffProfile

        u = User.objects.create_user(username, f"{username}@t.invalid", "pw")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_avc,
        )
        return u

    def _vc(self, username: str):
        from apps.accounts.models import StaffProfile

        u = User.objects.create_user(username, f"{username}@t.invalid", "pw")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_vc,
        )
        return u

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_pc_sees_scan_not_coverage_manager(self, mock_delay):
        Course.objects.create(
            code="8F-PC-1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        pc = self._pc("pc_8f_scan")
        c = Client()
        c.force_login(pc)
        r = c.get(self.url)
        self.assertContains(r, "Observatory AI scan", html=True)
        self.assertContains(r, "Run Observatory Scan", html=True)
        self.assertNotContains(r, "AI brief coverage manager", html=True)
        self.assertNotContains(r, "Snapshot JSON", html=True)
        n0 = ObservatoryAnalysisRun.objects.count()
        c.post(self.url, {})
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        mock_delay.assert_called_once()

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_pc_second_scan_same_day_blocked_with_daily_message(self, mock_delay):
        Course.objects.create(
            code="8F-PC-2",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        pc = self._pc("pc_8f_daily")
        c = Client()
        c.force_login(pc)
        c.post(self.url, {})
        run = ObservatoryAnalysisRun.objects.order_by("-pk").first()
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])
        n1 = ObservatoryAnalysisRun.objects.count()
        r = c.post(self.url, {}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n1)
        self.assertEqual(mock_delay.call_count, 1)
        self.assertContains(
            r,
            "A leadership AI brief was already generated for this scope today.",
            html=False,
        )
        r2 = c.get(self.url)
        self.assertContains(r2, "A leadership AI brief was already generated for this scope today.", html=False)
        self.assertNotContains(r2, "Run Observatory Scan", html=True)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_pc_cannot_scan_foreign_specialization_via_post(self, mock_delay):
        Course.objects.create(
            code="8F-PC-A",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        Course.objects.create(
            code="8F-PC-B",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Cyber Security",
            active=True,
        )
        pc = self._pc("pc_8f_foreign")
        c = Client()
        c.force_login(pc)
        c.post(
            f"{self.url}?scope_node_type=SPECIALIZATION&scope_node_key=Cyber Security",
            {},
        )
        run = ObservatoryAnalysisRun.objects.order_by("-pk").first()
        self.assertIsNotNone(run)
        snap = run.snapshot
        sj = snap.snapshot_json or {}
        ids = sj.get("snapshot_materialized_course_ids") or []
        codes = set(Course.objects.filter(pk__in=ids).values_list("code", flat=True))
        self.assertIn("8F-PC-A", codes)
        self.assertNotIn("8F-PC-B", codes)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_hou_unit_scan_once_per_day(self, mock_delay):
        Course.objects.create(
            code="8F-HOU-U",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="CE Unit",
            active=True,
        )
        hou = self._hou("hou_8f_unit")
        c = Client()
        c.force_login(hou)
        c.post(self.url, {})
        n1 = ObservatoryAnalysisRun.objects.count()
        c.post(self.url, {}, follow=True)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n1)
        self.assertEqual(mock_delay.call_count, 1)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_hou_coverage_manager_skips_child_scanned_today(self, mock_delay):
        Course.objects.create(
            code="8F-HOU-S1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="CE Unit",
            specialization="Track A",
            active=True,
        )
        Course.objects.create(
            code="8F-HOU-S2",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="CE Unit",
            specialization="Track B",
            active=True,
        )
        hou = self._hou("hou_8f_bulk")
        c = Client()
        c.force_login(hou)
        r0 = c.get(self.url)
        self.assertContains(r0, "AI brief coverage manager", html=True)
        constellation = build_observatory_scope_constellation(hou, {}, emit_scope_redirect=False)
        child_a = constellation.minis[0].scope
        create_observatory_analysis_run(hou, child_a)
        n0 = ObservatoryAnalysisRun.objects.count()
        r = c.post(
            self.url,
            {"observatory_post_action": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS},
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        self.assertEqual(mock_delay.call_count, 1)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_hod_department_scan_and_unit_coverage_manager(self, mock_delay):
        Course.objects.create(
            code="8F-HOD-U1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Mech Eng",
            unit="Unit Alpha",
            active=True,
        )
        Course.objects.create(
            code="8F-HOD-U2",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Mech Eng",
            unit="Unit Beta",
            active=True,
        )
        hod = self._hod("hod_8f", department="Mech Eng")
        c = Client()
        c.force_login(hod)
        r = c.get(self.url)
        self.assertContains(r, "AI brief coverage manager", html=True)
        self.assertContains(
            r,
            "Queues only visible child scopes that need an AI brief",
            html=False,
        )
        c.post(self.url, {})
        self.assertEqual(mock_delay.call_count, 1)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_avc_branch_scan_and_department_coverage_manager(self, mock_delay):
        Course.objects.create(
            code="8F-AVC-D1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Dept One",
            unit="U1",
            active=True,
        )
        Course.objects.create(
            code="8F-AVC-D2",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Dept Two",
            unit="U2",
            active=True,
        )
        avc = self._avc("avc_8f")
        c = Client()
        c.force_login(avc)
        r = c.get(self.url)
        self.assertContains(r, "AI brief coverage manager", html=True)
        c.post(self.url, {})
        self.assertEqual(mock_delay.call_count, 1)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_superuser_not_subject_to_daily_limit(self, mock_delay):
        su = User.objects.create_superuser("su_8f_nolimit", "su_8f_nolimit@t.invalid", "x")
        Course.objects.create(
            code="8F-SU-1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="D",
            unit="U",
            active=True,
        )
        c = Client()
        c.force_login(su)
        c.post(self.url, {})
        run = ObservatoryAnalysisRun.objects.order_by("-pk").first()
        run.status = ObservatoryAnalysisRun.Status.COMPLETED
        run.completed_at = timezone.now()
        run.save(update_fields=["status", "completed_at"])
        c.post(self.url, {})
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), 2)
        self.assertEqual(mock_delay.call_count, 2)

    def test_vc_overview_no_scan_controls_unchanged(self):
        Course.objects.create(
            code="8F-VC-1",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="D",
            unit="U",
            active=True,
        )
        vc = self._vc("vc_8f")
        c = Client()
        c.force_login(vc)
        r = c.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Observatory AI scan", html=True)
        self.assertNotContains(r, "Run Observatory Scan", html=True)
        self.assertNotContains(r, "AI brief coverage manager", html=True)

    def test_vc_post_scan_forbidden(self):
        vc = self._vc("vc_8f_post")
        c = Client()
        c.force_login(vc)
        self.assertEqual(c.post(self.url, {}).status_code, 403)

    @override_settings(OPENAI_API_KEY="")
    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_pc_openai_missing_no_run_created(self, mock_delay):
        Course.objects.create(
            code="8F-PC-OAI",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        pc = self._pc("pc_8f_oai")
        c = Client()
        c.force_login(pc)
        n0 = ObservatoryAnalysisRun.objects.count()
        c.post(self.url, {}, follow=True)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0)
        mock_delay.assert_not_called()

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_pc_active_scan_blocks_second_start(self, mock_delay):
        Course.objects.create(
            code="8F-PC-ACT",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        pc = self._pc("pc_8f_active")
        scope = resolve_leadership_course_scope(pc)
        create_observatory_analysis_run(pc, scope)
        c = Client()
        c.force_login(pc)
        n0 = ObservatoryAnalysisRun.objects.count()
        r = c.post(self.url, {}, follow=True)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0)
        mock_delay.assert_not_called()
        self.assertContains(r, "already in progress for this selected scope", html=False)

    def test_pc_scan_status_malformed_scope_still_200(self):
        Course.objects.create(
            code="8F-PC-SS",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        pc = self._pc("pc_8f_ss")
        c = Client()
        c.force_login(pc)
        r = c.get(f"{self.scan_status_url}?scope_node_type=UNIT")
        self.assertEqual(r.status_code, 200)
