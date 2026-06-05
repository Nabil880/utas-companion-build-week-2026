"""Observatory UI: superuser + designated leadership roles (Phase 5A scope constellation)."""

from __future__ import annotations

from dataclasses import replace
from unittest import mock
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.observatory.models import ObservatoryAnalysisRun
from apps.observatory.services.measurement import build_observatory_snapshot

User = get_user_model()


def _role(key: str) -> Role:
    r, _ = Role.objects.get_or_create(key=key, defaults={"name": key})
    return r


class ObservatoryUiAccessTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser("obs_ui_su", "obs_ui_su@t.invalid", "x")
        self.staff = User.objects.create_user("obs_ui_st", "obs_ui_st@t.invalid", "pass")

    def test_superuser_gets_200(self):
        c = Client()
        c.force_login(self.su)
        r = c.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-page", html=False)

    def test_non_superuser_forbidden(self):
        c = Client()
        c.force_login(self.staff)
        r = c.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 403)

    def test_anonymous_redirects_to_login(self):
        c = Client()
        r = c.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/accounts/login", r.url)


@override_settings(OPENAI_API_KEY="sk-ui-test-openai")
class ObservatoryUiContentTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser("obs_ui_su2", "obs_ui_su2@t.invalid", "x")
        self.client.force_login(self.su)

    def test_five_pillar_labels_present(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Teaching &amp; Learning Quality", html=True)
        self.assertContains(r, "Research &amp; Knowledge Production", html=True)
        self.assertContains(r, "Industry &amp; Employability", html=True)
        self.assertContains(r, "Innovation &amp; Entrepreneurship", html=True)
        self.assertContains(r, "Recognition &amp; External Visibility", html=True)

    def test_score_coverage_confidence_shown_together(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Overall summary", html=True)
        self.assertContains(r, "Evidence coverage", html=True)
        self.assertContains(r, "Confidence", html=True)
        body = r.content.decode("utf-8")
        self.assertGreaterEqual(body.count("Evidence coverage"), 3)

    def test_warnings_and_missing_panel(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertContains(r, "Warnings", html=True)
        self.assertContains(r, "Missing data", html=True)

    def test_superuser_sees_snapshot_json_block(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertContains(r, "Snapshot JSON", html=True)
        self.assertContains(r, "Snapshot JSON — superuser validation", html=False)
        self.assertContains(r, "observatory-json-pre", html=False)

    def test_observatory_scan_section_present(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertContains(r, "Observatory AI scan", html=True)
        self.assertContains(r, "Run Observatory Scan", html=True)

    def test_superuser_sees_ai_brief_coverage_manager(self):
        Course.objects.create(
            code="OBS-UI-6G",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="D6G",
            unit="U6G",
            active=True,
        )
        url = f"{reverse('observatory:overview')}?scope_node_type=BRANCH&scope_node_key={UtasBranch.MUSCAT}"
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "AI brief coverage manager", html=True)
        self.assertContains(r, "Queue scans for visible scopes needing attention", html=True)

    def test_superuser_sees_visible_scope_ai_brief_heading(self):
        Course.objects.create(
            code="OBS-UI-6I",
            title="t",
            branch=UtasBranch.MUSCAT,
            department="D6I",
            unit="U6I",
            active=True,
        )
        url = f"{reverse('observatory:overview')}?scope_node_type=BRANCH&scope_node_key={UtasBranch.MUSCAT}"
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Visible scope AI brief status", html=True)

    def test_hero_no_back_to_dashboard_link(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Back to Dashboard", html=True)

    def test_pillar_overlay_leadership_interpretation(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Leadership interpretation", html=True)
        self.assertContains(r, "What this pillar means", html=True)
        self.assertContains(r, "Suggested next actions", html=True)
        self.assertContains(r, 'data-obs-overlay-pane="teaching_learning"', html=False)
        self.assertContains(r, "Measurement", html=True)
        self.assertContains(r, "AI intelligence", html=True)

    def test_pillar_section_anchors_and_planet_links(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="pillar-teaching_learning"', html=False)
        self.assertContains(r, 'href="#pillar-teaching_learning"', html=False)
        self.assertContains(r, "observatory-planet--", html=False)
        self.assertContains(r, 'data-pillar-overlay="teaching_learning"', html=False)
        self.assertContains(r, "observatory-orbit-lane", html=False)
        self.assertContains(r, "observatory-planet-orb", html=False)
        self.assertContains(r, 'id="observatory-pillar-overlay"', html=False)
        self.assertContains(r, 'id="observatory-evidence-layer"', html=False)
        self.assertContains(r, "observatory-planet-control", html=False)
        self.assertContains(r, "observatory-pillar-overlay__close-btn", html=False)

    def test_executive_intelligence_brief_present(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Executive Intelligence Brief", html=True)
        self.assertContains(r, 'id="observatory-executive-brief"', html=False)
        self.assertNotContains(r, "Leadership readout", html=True)
        self.assertNotContains(r, "Teaching &amp; Learning evidence portfolio", html=True)
        self.assertContains(r, "AI brief:", html=False)
        self.assertContains(r, "Performance signal", html=True)
        self.assertContains(r, "Recommended next actions", html=True)
        self.assertContains(r, "Evidence details", html=True)

    def test_pillar_overlay_modes_on_controls(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode("utf-8")
        self.assertIn('data-pillar-overlay-mode="action"', body)
        self.assertIn('data-pillar-overlay-mode="evidence"', body)

    def test_teaching_learning_portfolio_in_overlay_not_hero(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'id="observatory-tl-portfolio"', html=False)
        self.assertContains(r, "Planning quality", html=True)
        self.assertContains(r, "Material delivery quality", html=True)
        self.assertContains(r, "Student support risk", html=True)
        self.assertContains(r, "observatory-tl-portfolio--overlay", html=False)

    def test_pillar_intelligence_not_flat_on_main_page(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'class="observatory-layer-title">Pillar Intelligence', html=False)

    def test_hero_subtitle_and_evidence_layer_copy(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Where institutional evidence becomes strategic direction.", html=True)
        self.assertNotContains(r, "Restricted internal evidence and measurement view", html=False)
        self.assertContains(r, "Evidence details", html=True)
        self.assertContains(r, "Snapshot JSON — superuser validation", html=False)
        self.assertContains(r, "observatory-hero-metric-strip__snapshot", html=False)
        self.assertContains(r, "Scope Constellation", html=False)
        self.assertNotContains(r, "Observatory Filter Validation Lab", html=False)

    def test_phase_3d_planet_rings_and_target_preview_controls(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode("utf-8")
        self.assertGreaterEqual(body.count("observatory-planet-halo--"), 5)
        self.assertContains(r, "observatory-planet-halo observatory-planet-halo--", html=False)
        self.assertContains(r, "observatory-planet-core", html=False)
        self.assertContains(r, 'id="observatory-eye-toggle"', html=False)
        self.assertContains(r, "observatory-eye-toggle", html=False)
        self.assertContains(r, 'data-preview-mode="actual"', html=False)
        self.assertContains(r, "Preview mode: Actual state", html=False)
        self.assertContains(r, "Current evidence state", html=True)
        self.assertContains(r, "Target state preview — visual only", html=True)
        self.assertContains(r, "Maximum maturity preview — visual only", html=True)
        self.assertContains(r, "--planet-coverage-intensity:", html=False)
        self.assertContains(r, "--planet-confidence-intensity:", html=False)

    def test_obs_vis_1_cinematic_dwarf_layers_present(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-dwarf__plasma", html=False)
        self.assertContains(r, "observatory-dwarf__granulation", html=False)
        self.assertContains(r, "observatory-dwarf__flare-ring", html=False)
        self.assertContains(r, "observatory-dwarf__limb-glow", html=False)
        self.assertContains(r, "observatory-dwarf__flare--one", html=False)

    def test_phase_3e_dwarf_evolution_present(self):
        r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-dwarf-state--", html=False)
        self.assertContains(r, "Current stellar state", html=False)
        self.assertContains(r, "observatory-stellar-state", html=False)
        self.assertContains(r, "Actual state:", html=False)
        self.assertContains(r, "observatory-target-label--target", html=False)
        self.assertContains(r, "observatory-target-label--max", html=False)

    def test_phase_3e_dwarf_dim_when_overall_score_low(self):
        def build_with_score(scope):
            snap = build_observatory_snapshot(scope)
            return replace(snap, overall_score=0.1)

        with patch("apps.observatory.views.build_observatory_snapshot", side_effect=build_with_score):
            r = self.client.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-dwarf-state--dim", html=False)
        self.assertContains(r, "Dim red dwarf", html=True)

    def test_phase_3e_dwarf_unknown_when_score_none(self):
        def build_no_score(scope):
            snap = build_observatory_snapshot(scope)
            return replace(snap, overall_score=None)

        with patch("apps.observatory.views.build_observatory_snapshot", side_effect=build_no_score):
            r = self.client.get(reverse("observatory:overview"))
        self.assertContains(r, "observatory-dwarf-state--unknown", html=False)
        self.assertContains(r, "Insufficient evidence", html=True)

    def test_tile_visible_superuser_not_lecturer(self):
        role_lec = _role("LECTURER_OBS_UI_TILE")
        su = User.objects.create_superuser("obs_tile_su", "obs_tile_su@t.invalid", "x")
        lec = User.objects.create_user("obs_tile_st", "obs_tile_st@t.invalid", "pass")
        StaffProfile.objects.create(
            user=lec,
            name="Lec",
            email=lec.email,
            branch=UtasBranch.MUSCAT,
            department="D",
            unit="U",
            role=role_lec,
        )
        c = Client()
        c.force_login(su)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Open Observatory", html=True)
        self.assertContains(r, "The Observatory", html=True)

        c.force_login(lec)
        r2 = c.get(reverse("dashboard_home"))
        self.assertEqual(r2.status_code, 200)
        self.assertNotContains(r2, "Open Observatory", html=True)


@override_settings(OPENAI_API_KEY="sk-ui-test-openai")
class ObservatoryUi5ELiteLeadershipTests(TestCase):
    """Phase 5E-lite / AI-8F: HoU overview shows leadership scan controls, not superuser-only tools."""

    def setUp(self):
        from apps.catalog.models import Course

        role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "HOU"})
        self.hou = User.objects.create_user("obs_ui_5e_hou", "obs_ui_5e_hou@t.invalid", "pw")
        StaffProfile.objects.create(
            user=self.hou,
            name="HoU5EUI",
            email=self.hou.email,
            branch=UtasBranch.MUSCAT,
            department="D5E",
            unit="U5E",
            role=role_hou,
        )
        Course.objects.create(
            code="OBS-UI-5E",
            title="t",
            unit="U5E",
            branch=UtasBranch.MUSCAT,
            department="D5E",
            active=True,
        )

    def test_hou_overview_shows_leadership_scan_not_superuser_tools(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Observatory AI scan", html=True)
        self.assertContains(r, "Run Observatory Scan", html=True)
        self.assertContains(r, "leadership AI brief", html=False)
        self.assertNotContains(r, "AI brief coverage manager", html=True)
        self.assertNotContains(r, "Visible scope AI brief status", html=True)
        self.assertNotContains(r, "Queue scans for visible scopes needing attention", html=False)
        self.assertContains(r, "AI brief:", html=False)
        self.assertContains(r, "Scope Constellation", html=False)
        self.assertContains(r, "Executive Intelligence Brief", html=True)
        self.assertNotContains(r, "Leadership readout", html=True)
        self.assertNotContains(r, "Teaching &amp; Learning evidence portfolio", html=True)
        self.assertContains(r, "Planning quality", html=True)
        self.assertContains(r, "Material delivery quality", html=True)
        self.assertContains(r, "Student support risk", html=True)
        self.assertContains(r, "Evidence details", html=True)
        self.assertNotContains(r, "Snapshot JSON", html=True)
        self.assertNotContains(r, "observatory-json-pre", html=False)
        self.assertNotContains(r, "superuser validation", html=False)
        self.assertContains(r, "Pillar measurements (live snapshot)", html=False)
        self.assertContains(r, "<h2>Metrics</h2>", html=False)
        self.assertContains(r, "Leadership interpretation", html=True)
        self.assertNotContains(r, "Snapshot JSON", html=True)

    def test_hou_sees_ai_brief_empty_state_when_no_run(self):
        c = Client()
        c.force_login(self.hou)
        r = c.get(reverse("observatory:overview"))
        self.assertContains(
            r,
            "No AI leadership brief has been generated for this scope yet.",
            html=False,
        )


@override_settings(OPENAI_API_KEY="sk-ui-test-openai")
class ObservatoryUiProgramCoordinatorTests(TestCase):
    """Phase AI-8E: Program Coordinator Observatory access (specialization scope only)."""

    def setUp(self):
        self.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR",
            defaults={"name": "Program Coordinator"},
        )
        self.role_lec, _ = Role.objects.get_or_create(key="LECTURER_OBS_PC_UI", defaults={"name": "Lecturer"})
        self.pc = User.objects.create_user("obs_ui_pc", "obs_ui_pc@t.invalid", "pw")
        StaffProfile.objects.create(
            user=self.pc,
            name="PC Observatory",
            email=self.pc.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="Computer Engineering",
            role=self.role_pc,
        )
        Course.objects.create(
            code="OBS-UI-PC1",
            title="PC scope course",
            unit="Computer Engineering",
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            specialization="Computer Engineering",
            active=True,
        )
        self.lec = User.objects.create_user("obs_ui_pc_lec", "obs_ui_pc_lec@t.invalid", "pw")
        StaffProfile.objects.create(
            user=self.lec,
            name="Lecturer",
            email=self.lec.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            role=self.role_lec,
        )

    def test_pc_dashboard_shows_observatory_tile(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "dashboard-observatory-feature", html=False)
        self.assertContains(r, "Where institutional evidence becomes strategic direction.", html=False)
        self.assertContains(r, "Open Observatory", html=True)

    def test_lecturer_dashboard_hides_observatory_tile(self):
        c = Client()
        c.force_login(self.lec)
        r = c.get(reverse("dashboard_home"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "dashboard-observatory-feature", html=False)
        self.assertNotContains(r, "Open Observatory", html=True)

    def test_pc_overview_200_and_specialization_scope(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("observatory:overview"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Scope Specialization · Computer Engineering", html=False)
        self.assertContains(r, "(SPECIALIZATION)", html=False)
        self.assertContains(r, "Executive Intelligence Brief", html=True)
        self.assertContains(r, "No child scopes are available from this view", html=False)

    def test_pc_overview_shows_scan_hides_superuser_controls(self):
        c = Client()
        c.force_login(self.pc)
        r = c.get(reverse("observatory:overview"))
        self.assertContains(r, "Observatory AI scan", html=True)
        self.assertContains(r, "Run Observatory Scan", html=True)
        self.assertNotContains(r, "AI brief coverage manager", html=True)
        self.assertNotContains(r, "Snapshot JSON", html=True)
        self.assertNotContains(r, "observatory-json-pre", html=False)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_pc_can_post_scan_for_own_specialization(self, mock_delay):
        c = Client()
        c.force_login(self.pc)
        n0 = ObservatoryAnalysisRun.objects.count()
        r = c.post(reverse("observatory:overview"), {})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        mock_delay.assert_called_once()

    def test_pc_without_specialization_forbidden(self):
        bare = User.objects.create_user("obs_ui_pc_nospec", "obs_ui_pc_nospec@t.invalid", "pw")
        StaffProfile.objects.create(
            user=bare,
            name="PC No Spec",
            email=bare.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit="Computer Engineering",
            specialization="",
            role=self.role_pc,
        )
        c = Client()
        c.force_login(bare)
        self.assertEqual(c.get(reverse("observatory:overview")).status_code, 403)
        self.assertNotContains(c.get(reverse("dashboard_home")), "Open Observatory", html=True)
