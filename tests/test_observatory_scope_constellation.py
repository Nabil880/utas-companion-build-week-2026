"""Phase 5A: Observatory scope constellation (role-aware navigation)."""

from __future__ import annotations

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.leadership_course_scope import LeadershipScopeType, resolve_leadership_course_scope
from apps.catalog.models import Course
from apps.observatory.models import ObservatoryAnalysisRun, ObservatoryMetricSnapshot
from apps.observatory.services.scope_constellation import (
    SCOPE_NODE_KEY,
    SCOPE_NODE_TYPE,
    SN_BRANCH,
    SN_DEPARTMENT,
    SN_UNIT,
    build_observatory_scope_constellation,
    merged_scope_params_from_request,
    observatory_home_overview_url,
    observatory_overview_allowed,
    observatory_safe_post_redirect_query,
)

User = get_user_model()


def _role(key: str) -> Role:
    r, _ = Role.objects.get_or_create(key=key, defaults={"name": key})
    return r


@override_settings(OPENAI_API_KEY="sk-test-scope-constellation")
class ObservatoryScopeConstellationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou = _role("HOU")
        cls.role_hod = _role("HOD")
        cls.role_avc = _role("AVC")
        cls.role_vc = _role("VC")
        cls.role_lec = _role("LECTURER_OBS_CONST")

    def setUp(self):
        self.url = reverse("observatory:overview")

    def tearDown(self):
        ObservatoryAnalysisRun.objects.all().delete()
        ObservatoryMetricSnapshot.objects.all().delete()

    def _course(self, code: str, *, branch: str = UtasBranch.MUSCAT, department: str, unit: str, spec: str = ""):
        return Course.objects.create(
            code=code,
            title=f"Title {code}",
            branch=branch,
            department=department,
            unit=unit,
            specialization=spec or "",
            active=True,
        )

    def test_superuser_global_and_branch_minis(self):
        self._course("OSC-SU-1", department="Engineering", unit="Computer Engineering")
        self._course("OSC-SU-2", branch=UtasBranch.SOHAR, department="Science", unit="Physics Unit")
        su = User.objects.create_superuser("osc_su", "osc_su@t.invalid", "x")
        c = build_observatory_scope_constellation(su, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.GLOBAL)
        self.assertEqual(c.active_scope.scope_type, LeadershipScopeType.GLOBAL)
        self.assertGreaterEqual(len(c.minis), 1)
        self.assertTrue(any(m.scope.scope_type == LeadershipScopeType.BRANCH for m in c.minis))

    def test_vc_global_branch_minis(self):
        self._course("OSC-VC-1", department="Eng", unit="CE")
        u = User.objects.create_user("osc_vc", "osc_vc@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="VC User",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_vc,
        )
        c = build_observatory_scope_constellation(u, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.GLOBAL)

    def test_avc_branch_department_minis(self):
        self._course("OSC-AV-1", department="Dept A", unit="U1")
        self._course("OSC-AV-2", department="Dept B", unit="U2")
        u = User.objects.create_user("osc_avc", "osc_avc@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="AVC",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_avc,
        )
        c = build_observatory_scope_constellation(u, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.BRANCH)
        types = {m.scope.scope_type for m in c.minis}
        self.assertIn(LeadershipScopeType.DEPARTMENT, types)

    def test_hod_department_unit_minis(self):
        self._course("OSC-HD-1", department="Mechanical Eng", unit="Thermo")
        self._course("OSC-HD-2", department="Mechanical Eng", unit="Design")
        u = User.objects.create_user("osc_hod", "osc_hod@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Mechanical Eng",
            unit="",
            role=self.role_hod,
        )
        c = build_observatory_scope_constellation(u, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.DEPARTMENT)
        self.assertTrue(any(m.scope.scope_type == LeadershipScopeType.UNIT for m in c.minis))

    def test_hou_unit_specialization_minis(self):
        self._course("OSC-HU-1", department="CE Dept", unit="Computer Engineering", spec="AI Track")
        self._course("OSC-HU-2", department="CE Dept", unit="Computer Engineering", spec="Systems Track")
        u = User.objects.create_user("osc_hou", "osc_hou@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="CE Dept",
            unit="Computer Engineering",
            role=self.role_hou,
        )
        c = build_observatory_scope_constellation(u, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.UNIT)
        self.assertTrue(any(m.scope.scope_type == LeadershipScopeType.SPECIALIZATION for m in c.minis))

    def test_get_branch_changes_active_scope_superuser(self):
        self._course("OSC-G1", department="D", unit="U")
        su = User.objects.create_superuser("osc_g", "osc_g@t.invalid", "x")
        br = UtasBranch.MUSCAT
        c = build_observatory_scope_constellation(
            su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: br},
        )
        self.assertEqual(c.active_scope.scope_type, LeadershipScopeType.BRANCH)
        self.assertEqual((c.active_scope.branch or "").strip(), br)

    def test_get_branch_sets_parent_nav_on_constellation(self):
        self._course("OSC-G1", department="D", unit="U")
        su = User.objects.create_superuser("osc_g2", "osc_g2@t.invalid", "x")
        br = UtasBranch.MUSCAT
        c = build_observatory_scope_constellation(
            su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: br},
        )
        self.assertIsNotNone(c.parent_nav)
        self.assertIn("/observatory/", c.parent_nav.href)
        self.assertEqual(c.parent_nav.muted_caption, "Return to role scope")

    def test_constellation_grid_class_in_page(self):
        self._course("OSC-P1", department="D", unit="U")
        su = User.objects.create_superuser("osc_p", "osc_p@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-scope-constellation__grid", html=False)
        self.assertContains(r, "Scope Constellation", html=False)

    def test_dropdown_filter_controls_not_on_main_page(self):
        self._course("OSC-NP1", department="D", unit="U")
        su = User.objects.create_superuser("osc_np", "osc_np@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'name="preview_academic_year"', html=False)
        self.assertNotContains(r, 'name="preview_semester"', html=False)
        self.assertNotContains(r, 'name="preview_scope_type"', html=False)

    def test_lecturer_forbidden(self):
        u = User.objects.create_user("osc_lec", "osc_lec@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="Lec",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="D",
            unit="U",
            role=self.role_lec,
        )
        self.assertFalse(observatory_overview_allowed(u))
        client = Client()
        client.force_login(u)
        self.assertEqual(client.get(self.url).status_code, 403)

    @mock.patch("apps.observatory.views.run_observatory_analysis_pipeline.delay")
    def test_hou_can_post_scan(self, mock_delay):
        self._course("OSC-POST1", department="D", unit="CE", spec="S1")
        u = User.objects.create_user("osc_hou_p", "osc_hou_p@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="D",
            unit="CE",
            role=self.role_hou,
        )
        client = Client()
        client.force_login(u)
        n0 = ObservatoryAnalysisRun.objects.count()
        self.assertEqual(client.post(self.url, {}).status_code, 302)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), n0 + 1)
        mock_delay.assert_called_once()

    def test_get_preview_does_not_create_runs(self):
        self._course("OSC-R1", department="D", unit="U")
        su = User.objects.create_superuser("osc_r", "osc_r@t.invalid", "x")
        before_r = ObservatoryAnalysisRun.objects.count()
        before_s = ObservatoryMetricSnapshot.objects.count()
        client = Client()
        client.force_login(su)
        client.get(self.url, {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT})
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), before_r)
        self.assertEqual(ObservatoryMetricSnapshot.objects.count(), before_s)

    def test_constellation_hero_class_and_order_before_evidence(self):
        self._course("OSC-ORD1", department="D", unit="U")
        su = User.objects.create_superuser("osc_ord", "osc_ord@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url)
        self.assertEqual(r.status_code, 200)
        body = r.content.decode("utf-8")
        self.assertIn("observatory-scope-constellation--hero", body)
        hero_start = body.find("observatory-hero observatory-full-bleed")
        self.assertGreaterEqual(hero_start, 0)
        hero_end = body.find("</section>", hero_start)
        self.assertGreater(hero_end, hero_start)
        hero_chunk = body[hero_start:hero_end]
        self.assertIn("observatory-scope-constellation--hero", hero_chunk)
        self.assertNotIn("observatory-evidence-layer", hero_chunk)
        hi = body.find("observatory-hero-metric-strip")
        ci = body.find("observatory-scope-constellation--hero")
        ei = body.find("observatory-evidence-layer")
        self.assertGreaterEqual(hi, 0)
        self.assertGreater(ci, hi)
        self.assertGreater(ei, ci)
        self.assertNotIn("observatory-control-deck", body)

    def test_parent_dwarf_when_drilled_not_back_button(self):
        self._course("OSC-AC1", department="D1", unit="U1")
        self._course("OSC-AC2", department="D2", unit="U2")
        su = User.objects.create_superuser("osc_ac", "osc_ac@t.invalid", "x")
        client = Client()
        client.force_login(su)
        br = UtasBranch.MUSCAT
        r = client.get(self.url, {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: br})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-parent-dwarf", html=False)
        self.assertContains(r, "Return to role scope", html=False)
        self.assertNotContains(r, "Back to role scope", html=False)

    def test_constellation_subtitle_copy(self):
        self._course("OSC-ST1", department="D", unit="U")
        su = User.objects.create_superuser("osc_st", "osc_st@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Select a dwarf to refocus the Observatory.", html=False)

    def test_scope_trail_single_segment_at_global_home(self):
        su = User.objects.create_superuser("osc_tr0", "osc_tr0@t.invalid", "x")
        c = build_observatory_scope_constellation(su, {})
        self.assertEqual(len(c.scope_trail), 1)
        self.assertIn("Global", c.scope_trail[0].label)

    def test_scope_trail_multi_segment_branch_drill(self):
        self._course("OSC-TR1", department="Eng", unit="CE")
        su = User.objects.create_superuser("osc_tr1", "osc_tr1@t.invalid", "x")
        c = build_observatory_scope_constellation(
            su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
        )
        labels = [t.label for t in c.scope_trail]
        self.assertGreaterEqual(len(labels), 2)
        self.assertEqual(labels[-1], c.active_scope.display_label)

    def test_overview_renders_5d_trail_and_mini_dwarf_polish_classes(self):
        self._course("OSC-5D1", department="Eng", unit="CE")
        su = User.objects.create_superuser("osc_5d", "osc_5d@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-scope-trail", html=False)
        self.assertContains(r, "Current Observatory path", html=False)
        self.assertContains(r, "observatory-scope-trail__item", html=False)
        self.assertContains(r, "observatory-mini-dwarf__orb", html=False)
        self.assertContains(r, "observatory-mini-dwarf__halo", html=False)

    def test_drilled_overview_parent_5d_ascend_class(self):
        self._course("OSC-5DP", department="Ddp", unit="Udp")
        su = User.objects.create_superuser("osc_5dp", "osc_5dp@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url, {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT})
        self.assertContains(r, "observatory-parent-dwarf--ascend", html=False)


@override_settings(OPENAI_API_KEY="sk-test-scope-constellation")
class ObservatoryScopeConstellationPhase5CSafetyTests(TestCase):
    """Phase 5C: invalid / out-of-scope GET navigation falls back safely."""

    @classmethod
    def setUpTestData(cls):
        cls.role_hou = _role("HOU")
        cls.role_hod = _role("HOD")
        cls.role_avc = _role("AVC")
        cls.role_vc = _role("VC")

    def setUp(self):
        self.url = reverse("observatory:overview")

    def _course(self, code: str, *, branch: str = UtasBranch.MUSCAT, department: str, unit: str, spec: str = ""):
        return Course.objects.create(
            code=code,
            title=f"Title {code}",
            branch=branch,
            department=department,
            unit=unit,
            specialization=spec or "",
            active=True,
        )

    def test_unknown_scope_node_type_redirects(self):
        self._course("5C-U1", department="D", unit="U")
        su = User.objects.create_superuser("5c_u", "5c_u@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url, {SCOPE_NODE_TYPE: "NOT_A_REAL_TYPE", SCOPE_NODE_KEY: "X"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, observatory_home_overview_url(resolve_leadership_course_scope(su)))

    def test_missing_scope_node_key_redirects(self):
        self._course("5C-M1", department="D", unit="U")
        su = User.objects.create_superuser("5c_m", "5c_m@t.invalid", "x")
        client = Client()
        client.force_login(su)
        r = client.get(self.url, {SCOPE_NODE_TYPE: "BRANCH"})
        self.assertEqual(r.status_code, 302)

    def test_hou_out_of_scope_specialization_redirects(self):
        self._course("5C-H1", department="Eng", unit="AlphaUnit", spec="S1")
        self._course("5C-H2", department="Eng", unit="BetaUnit", spec="S2")
        u = User.objects.create_user("5c_hou", "5c_hou@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="AlphaUnit",
            role=self.role_hou,
        )
        home = resolve_leadership_course_scope(u)
        client = Client()
        client.force_login(u)
        r = client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "S2",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "Eng",
                SN_UNIT: "BetaUnit",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, observatory_home_overview_url(home))

    def test_hou_invalid_unit_get_redirects(self):
        self._course("5C-HU1", department="Eng", unit="MyUnit", spec="A")
        u = User.objects.create_user("5c_hou2", "5c_hou2@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU2",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="MyUnit",
            role=self.role_hou,
        )
        home = resolve_leadership_course_scope(u)
        client = Client()
        client.force_login(u)
        r = client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "AlienUnit",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "Eng",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, observatory_home_overview_url(home))

    def test_hod_unit_outside_department_redirects(self):
        self._course("5C-HD1", department="Mech", unit="T1")
        self._course("5C-HD2", department="Elec", unit="E1")
        u = User.objects.create_user("5c_hod", "5c_hod@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Mech",
            unit="",
            role=self.role_hod,
        )
        home = resolve_leadership_course_scope(u)
        client = Client()
        client.force_login(u)
        r = client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "E1",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "Elec",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, observatory_home_overview_url(home))

    def test_avc_department_outside_branch_redirects(self):
        self._course("5C-AV1", branch=UtasBranch.MUSCAT, department="D1", unit="U1")
        self._course("5C-AV2", branch=UtasBranch.SOHAR, department="D2", unit="U2")
        u = User.objects.create_user("5c_avc", "5c_avc@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="AVC",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_avc,
        )
        home = resolve_leadership_course_scope(u)
        client = Client()
        client.force_login(u)
        r = client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "DEPARTMENT",
                SCOPE_NODE_KEY: "D2",
                SN_BRANCH: UtasBranch.SOHAR,
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, observatory_home_overview_url(home))

    def test_vc_valid_branch_still_200(self):
        self._course("5C-VC1", department="D", unit="U")
        u = User.objects.create_user("5c_vc", "5c_vc@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="VC",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_vc,
        )
        client = Client()
        client.force_login(u)
        r = client.get(self.url, {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT})
        self.assertEqual(r.status_code, 200)

    def test_out_of_scope_emit_false_active_equals_home(self):
        self._course("5C-SF1", department="Eng", unit="UOnly", spec="Z")
        self._course("5C-SF2", department="Eng", unit="Other", spec="Z")
        u = User.objects.create_user("5c_sf", "5c_sf@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU3",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="UOnly",
            role=self.role_hou,
        )
        home = resolve_leadership_course_scope(u)
        c = build_observatory_scope_constellation(
            u,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "Z",
                SN_UNIT: "Other",
                SN_DEPARTMENT: "Eng",
                SN_BRANCH: UtasBranch.MUSCAT,
            },
            emit_scope_redirect=False,
        )
        self.assertIsNone(c.scope_get_redirect)
        self.assertEqual(c.active_scope.scope_type, home.scope_type)
        self.assertEqual((c.active_scope.unit or "").strip(), (home.unit or "").strip())

    def test_valid_child_get_still_resolves_active(self):
        self._course("5C-V1", department="D", unit="U")
        su = User.objects.create_superuser("5c_v", "5c_v@t.invalid", "x")
        c = build_observatory_scope_constellation(
            su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
            emit_scope_redirect=False,
        )
        self.assertEqual(c.active_scope.scope_type, LeadershipScopeType.BRANCH)

    def test_parent_dwarf_href_under_home_for_hou_spec(self):
        self._course("5C-P1", department="Eng", unit="UU", spec="SpX")
        u = User.objects.create_user("5c_ph", "5c_ph@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU4",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="UU",
            role=self.role_hou,
        )
        client = Client()
        client.force_login(u)
        r = client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "SpX",
                SN_UNIT: "UU",
                SN_DEPARTMENT: "Eng",
                SN_BRANCH: UtasBranch.MUSCAT,
            },
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "observatory-parent-dwarf", html=False)
        self.assertContains(r, "scope_node_type=UNIT", html=False)


@override_settings(OPENAI_API_KEY="sk-test-scope-constellation")
class ObservatoryPostRedirectQuery5C1Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hou = _role("HOU")

    def _course(self, code: str, *, branch: str = UtasBranch.MUSCAT, department: str, unit: str, spec: str = ""):
        return Course.objects.create(
            code=code,
            title=f"Title {code}",
            branch=branch,
            department=department,
            unit=unit,
            specialization=spec or "",
            active=True,
        )

    def _canonical_q(self, user):
        home = resolve_leadership_course_scope(user)
        u = observatory_home_overview_url(home)
        return u.split("?", 1)[1] if "?" in u else ""

    def test_safe_post_redirect_empty_without_scope_params(self):
        su = User.objects.create_superuser("p5c1_e", "p5c1_e@t.invalid", "x")
        self.assertEqual(observatory_safe_post_redirect_query(su, {}), "")
        self.assertEqual(observatory_safe_post_redirect_query(su, None), "")

    def test_safe_post_redirect_malformed_strips_to_canonical_home_superuser(self):
        self._course("P5C1-M1", department="Eng", unit="CE")
        su = User.objects.create_superuser("p5c1_m", "p5c1_m@t.invalid", "x")
        q = observatory_safe_post_redirect_query(su, {SCOPE_NODE_TYPE: "BRANCH"})
        self.assertEqual(q, self._canonical_q(su))

    def test_safe_post_redirect_valid_branch_preserves_nav_query(self):
        self._course("P5C1-B1", department="Eng", unit="CE")
        su = User.objects.create_superuser("p5c1_b", "p5c1_b@t.invalid", "x")
        q = observatory_safe_post_redirect_query(
            su,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.MUSCAT},
        )
        self.assertIn("scope_node_type=BRANCH", q)
        self.assertIn(UtasBranch.MUSCAT, q)

    def test_safe_post_redirect_hou_out_of_home_branch_resets_to_canonical_home(self):
        self._course("P5C1-H1", department="Eng", unit="UU")
        self._course("P5C1-H2", branch=UtasBranch.SOHAR, department="Sci", unit="SU")
        u = User.objects.create_user("p5c1_h", "p5c1_h@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU5C1",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Eng",
            unit="UU",
            role=self.role_hou,
        )
        q = observatory_safe_post_redirect_query(
            u,
            {SCOPE_NODE_TYPE: "BRANCH", SCOPE_NODE_KEY: UtasBranch.SOHAR},
        )
        self.assertEqual(q, self._canonical_q(u))

    def test_merged_scope_params_combines_get_and_post(self):
        rf = RequestFactory()
        req = rf.post(
            f"/observatory/?{SCOPE_NODE_TYPE}=BRANCH",
            {SCOPE_NODE_KEY: UtasBranch.MUSCAT},
        )
        merged = merged_scope_params_from_request(req)
        self.assertEqual(merged[SCOPE_NODE_TYPE], "BRANCH")
        self.assertEqual(merged[SCOPE_NODE_KEY], UtasBranch.MUSCAT)

    def test_incoming_scope_query_accepted_false_on_malformed_constellation(self):
        su = User.objects.create_superuser("p5c1_i", "p5c1_i@t.invalid", "x")
        c = build_observatory_scope_constellation(
            su,
            {SCOPE_NODE_TYPE: "BRANCH"},
            emit_scope_redirect=False,
        )
        self.assertFalse(c.incoming_scope_query_accepted)


@override_settings(OPENAI_API_KEY="sk-test-scope-constellation")
class ObservatoryProgramCoordinatorScopeTests(TestCase):
    """Phase AI-8E: Program Coordinator specialization home scope."""

    @classmethod
    def setUpTestData(cls):
        cls.role_pc = _role("PROGRAM_COORDINATOR")
        cls.role_hou = _role("HOU")
        cls.role_hod = _role("HOD")
        cls.role_avc = _role("AVC")
        cls.role_vc = _role("VC")
        cls.role_lec = _role("LECTURER_PC_SCOPE")

    def setUp(self):
        self.url = reverse("observatory:overview")
        self.scan_status_url = reverse("observatory:scan_status")

    def _course(self, code: str, *, branch: str = UtasBranch.MUSCAT, department: str, unit: str, spec: str = ""):
        return Course.objects.create(
            code=code,
            title=f"Title {code}",
            branch=branch,
            department=department,
            unit=unit,
            specialization=spec or "",
            active=True,
        )

    def _pc_user(self, username: str, *, spec: str, unit: str = "Computer Engineering"):
        u = User.objects.create_user(username, f"{username}@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name=username,
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Engineering",
            unit=unit,
            specialization=spec,
            role=self.role_pc,
        )
        return u

    def test_pc_home_scope_is_specialization(self):
        self._course("PC-S1", department="Engineering", unit="Computer Engineering", spec="Computer Engineering")
        self._course("PC-S2", department="Engineering", unit="Computer Engineering", spec="Other Track")
        u = self._pc_user("pc_scope", spec="Computer Engineering")
        home = resolve_leadership_course_scope(u)
        self.assertEqual(home.scope_type, LeadershipScopeType.SPECIALIZATION)
        self.assertEqual((home.specialization or "").strip(), "Computer Engineering")
        self.assertIn("PC-S1", home.course_codes)
        self.assertNotIn("PC-S2", home.course_codes)

    def test_pc_without_specialization_none_scope_and_not_allowed(self):
        u = self._pc_user("pc_nospec", spec="")
        home = resolve_leadership_course_scope(u)
        self.assertEqual(home.scope_type, LeadershipScopeType.NONE)
        self.assertFalse(observatory_overview_allowed(u))

    def test_pc_constellation_no_child_minis(self):
        self._course("PC-M1", department="Engineering", unit="CE", spec="Computer Engineering")
        u = self._pc_user("pc_mini", spec="Computer Engineering")
        c = build_observatory_scope_constellation(u, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.SPECIALIZATION)
        self.assertEqual(c.active_scope.scope_type, LeadershipScopeType.SPECIALIZATION)
        self.assertEqual(len(c.minis), 0)

    def test_pc_cannot_access_unit_scope_via_get(self):
        self._course("PC-U1", department="Engineering", unit="AlphaUnit", spec="Computer Engineering")
        self._course("PC-U2", department="Engineering", unit="BetaUnit", spec="Other")
        u = self._pc_user("pc_safe", spec="Computer Engineering")
        home = resolve_leadership_course_scope(u)
        client = Client()
        client.force_login(u)
        r = client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: "BetaUnit",
                SN_BRANCH: UtasBranch.MUSCAT,
                SN_DEPARTMENT: "Engineering",
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, observatory_home_overview_url(home))

    def test_pc_cannot_access_foreign_specialization_via_get(self):
        self._course("PC-F1", department="Engineering", unit="CE", spec="Computer Engineering")
        self._course("PC-F2", department="Engineering", unit="CE", spec="Cyber Security")
        u = self._pc_user("pc_foreign", spec="Computer Engineering")
        home = resolve_leadership_course_scope(u)
        client = Client()
        client.force_login(u)
        r = client.get(
            self.url,
            {
                SCOPE_NODE_TYPE: "SPECIALIZATION",
                SCOPE_NODE_KEY: "Cyber Security",
                SN_UNIT: "CE",
                SN_DEPARTMENT: "Engineering",
                SN_BRANCH: UtasBranch.MUSCAT,
            },
        )
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, observatory_home_overview_url(home))

    def test_pc_scan_status_malformed_query_no_redirect(self):
        self._course("PC-SS1", department="Engineering", unit="CE", spec="Computer Engineering")
        u = self._pc_user("pc_ss", spec="Computer Engineering")
        client = Client()
        client.force_login(u)
        r = client.get(self.scan_status_url, {SCOPE_NODE_TYPE: "BRANCH"})
        self.assertEqual(r.status_code, 200)
        c = build_observatory_scope_constellation(u, {SCOPE_NODE_TYPE: "BRANCH"}, emit_scope_redirect=False)
        self.assertEqual(c.active_scope.scope_type, LeadershipScopeType.SPECIALIZATION)

    def test_regression_hou_still_unit(self):
        self._course("PC-RH1", department="D", unit="U1")
        u = User.objects.create_user("pc_r_hou", "pc_r_hou@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="D",
            unit="U1",
            role=self.role_hou,
        )
        self.assertEqual(resolve_leadership_course_scope(u).scope_type, LeadershipScopeType.UNIT)

    def test_regression_hod_still_department(self):
        self._course("PC-RD1", department="Mech", unit="U")
        u = User.objects.create_user("pc_r_hod", "pc_r_hod@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoD",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="Mech",
            unit="",
            role=self.role_hod,
        )
        self.assertEqual(resolve_leadership_course_scope(u).scope_type, LeadershipScopeType.DEPARTMENT)

    def test_regression_avc_still_branch(self):
        self._course("PC-RA1", department="D", unit="U")
        u = User.objects.create_user("pc_r_avc", "pc_r_avc@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="AVC",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_avc,
        )
        self.assertEqual(resolve_leadership_course_scope(u).scope_type, LeadershipScopeType.BRANCH)

    def test_regression_vc_still_global(self):
        u = User.objects.create_user("pc_r_vc", "pc_r_vc@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="VC",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department="",
            unit="",
            role=self.role_vc,
        )
        self.assertEqual(resolve_leadership_course_scope(u).scope_type, LeadershipScopeType.GLOBAL)


@override_settings(OPENAI_API_KEY="sk-test-scope-hierarchy")
class ObservatoryScopeConstellationHierarchyTests(TestCase):
    """Constellation child scopes must follow GLOBAL→BRANCH→DEPARTMENT→UNIT→SPECIALIZATION."""

    EECE_UNIT = "Electrical, Electronics & Computer Engineering"
    ENGINEERING_DEPT = "Engineering"

    def setUp(self):
        self.role_hou = _role("HOU")
        self.role_pc = _role("PROGRAM_COORDINATOR")

    def _course(self, code: str, *, department: str, unit: str, spec: str = ""):
        return Course.objects.create(
            code=code,
            title=f"Title {code}",
            branch=UtasBranch.MUSCAT,
            department=department,
            unit=unit,
            specialization=spec or "",
            active=True,
        )

    def _seed_engineering_hierarchy(self):
        dept = self.ENGINEERING_DEPT
        unit = self.EECE_UNIT
        self._course("HIER-CE", department=dept, unit=unit, spec="Computer Engineering")
        self._course("HIER-EE", department=dept, unit=unit, spec="Electrical Engineering")
        self._course(
            "HIER-BAD",
            department=dept,
            unit="Computer Engineering",
            spec="Computer Engineering",
        )

    def test_superuser_department_children_are_units_only(self):
        self._seed_engineering_hierarchy()
        su = User.objects.create_superuser("hier_su", "hier_su@t.invalid", "x")
        c = build_observatory_scope_constellation(
            su,
            {
                SCOPE_NODE_TYPE: "DEPARTMENT",
                SCOPE_NODE_KEY: self.ENGINEERING_DEPT,
                SN_BRANCH: UtasBranch.MUSCAT,
            },
        )
        self.assertEqual(c.active_scope.scope_type, LeadershipScopeType.DEPARTMENT)
        self.assertGreaterEqual(len(c.minis), 1)
        self.assertTrue(all(m.scope.scope_type == LeadershipScopeType.UNIT for m in c.minis))
        unit_labels = {(m.scope.unit or "").strip() for m in c.minis}
        self.assertIn(self.EECE_UNIT, unit_labels)
        self.assertNotIn("Computer Engineering", unit_labels)

    def test_superuser_unit_shows_specialization_children(self):
        self._seed_engineering_hierarchy()
        su = User.objects.create_superuser("hier_su2", "hier_su2@t.invalid", "x")
        c = build_observatory_scope_constellation(
            su,
            {
                SCOPE_NODE_TYPE: "UNIT",
                SCOPE_NODE_KEY: self.EECE_UNIT,
                SN_DEPARTMENT: self.ENGINEERING_DEPT,
                SN_BRANCH: UtasBranch.MUSCAT,
            },
        )
        self.assertEqual(c.active_scope.scope_type, LeadershipScopeType.UNIT)
        self.assertTrue(all(m.scope.scope_type == LeadershipScopeType.SPECIALIZATION for m in c.minis))
        spec_labels = {(m.scope.specialization or "").strip() for m in c.minis}
        self.assertIn("Computer Engineering", spec_labels)
        self.assertIn("Electrical Engineering", spec_labels)

    def test_hou_unit_home_specialization_children_unchanged(self):
        dept = "CE Dept"
        unit = self.EECE_UNIT
        self._course("HIER-HOU-1", department=dept, unit=unit, spec="Computer Engineering")
        self._course("HIER-HOU-2", department=dept, unit=unit, spec="Electronics and Communication Engineering")
        u = User.objects.create_user("hier_hou", "hier_hou@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="HoU EECE",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department=dept,
            unit=unit,
            role=self.role_hou,
        )
        c = build_observatory_scope_constellation(u, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.UNIT)
        spec_labels = {(m.scope.specialization or "").strip() for m in c.minis}
        self.assertIn("Computer Engineering", spec_labels)
        self.assertNotIn(self.EECE_UNIT, spec_labels)

    def test_pc_specialization_home_no_children(self):
        dept = self.ENGINEERING_DEPT
        unit = self.EECE_UNIT
        self._course("HIER-PC", department=dept, unit=unit, spec="Computer Engineering")
        u = User.objects.create_user("hier_pc", "hier_pc@t.invalid", "pass")
        StaffProfile.objects.create(
            user=u,
            name="PC CE",
            email=u.email,
            branch=UtasBranch.MUSCAT,
            department=dept,
            unit=unit,
            specialization="Computer Engineering",
            role=self.role_pc,
        )
        c = build_observatory_scope_constellation(u, {})
        self.assertEqual(c.home_scope.scope_type, LeadershipScopeType.SPECIALIZATION)
        self.assertEqual(len(c.minis), 0)
