"""BS-5A: CertificateRequest branch_snapshot stamping and display."""

from __future__ import annotations

from datetime import date

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.certificates.certificate_docx import TEMPLATE_FILES
from apps.certificates.models import CertificateRecipient, CertificateRequest

from tests.certificates_test_helpers import ensure_saved_signature

User = get_user_model()

U = "Computer Engineering"
DEPT = "Engineering & Technology"


def _guest_speaker_create_payload(**extra):
    payload = {
        "certificate_type": CertificateRequest.CertificateType.APPRECIATION,
        "category": CertificateRequest.Category.GUEST_SPEAKER,
        "event_name": "Branch test lecture",
        "event_date": "2026-03-01",
        "certificate_date": "2026-03-10",
        "lecture_or_topic_title": "Topic",
        "recipients-TOTAL_FORMS": 1,
        "recipients-INITIAL_FORMS": 0,
        "recipients-MIN_NUM_FORMS": 0,
        "recipients-MAX_NUM_FORMS": 50,
        "recipients-0-title_prefix": "",
        "recipients-0-full_name": "Guest Name",
        "recipients-0-designation": "",
        "recipients-0-organization": "",
        "recipients-0-pronoun_style": "",
        "recipients-0-id": "",
        "recipients-0-DELETE": "",
    }
    payload.update(extra)
    return payload


class CertificatesBranchScopeBS5ATests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})

        cls.user_hr_muscat = User.objects.create_user(
            "bs5a_hr_muscat", "bs5a_muscat@example.com", "testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hr_muscat,
            name="HR Muscat",
            email="bs5a_muscat@example.com",
            role=cls.role_hr,
            unit=U,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
        )

        cls.user_hr_nizwa = User.objects.create_user(
            "bs5a_hr_nizwa", "bs5a_nizwa@example.com", "testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hr_nizwa,
            name="HR Nizwa",
            email="bs5a_nizwa@example.com",
            role=cls.role_hr,
            unit=U,
            department=DEPT,
            branch=UtasBranch.NIZWA,
        )

        cls.user_hr_no_branch = User.objects.create_user(
            "bs5a_hr_blank", "bs5a_blank@example.com", "testpass123"
        )
        StaffProfile.objects.create(
            user=cls.user_hr_no_branch,
            name="HR Blank Branch",
            email="bs5a_blank@example.com",
            role=cls.role_hr,
            unit=U,
            department=DEPT,
            branch="",
        )

        cls.user_su = User.objects.create_superuser(
            "bs5a_su", "bs5a_su@example.com", "testpass123"
        )

    def _create_url(self):
        return reverse(
            "certificates:create",
            kwargs={"cert_type_slug": "appreciation", "category_slug": "guest_speaker"},
        )

    def test_non_superuser_create_stamps_branch_from_profile(self):
        c = Client()
        c.force_login(self.user_hr_muscat)
        r = c.post(self._create_url(), _guest_speaker_create_payload())
        self.assertEqual(r.status_code, 302)
        req = CertificateRequest.objects.order_by("-pk").first()
        self.assertEqual(req.branch_snapshot, UtasBranch.MUSCAT)
        self.assertEqual(req.unit_snapshot, U)
        self.assertEqual(req.department_snapshot, DEPT)

    def test_non_superuser_blank_branch_cannot_create(self):
        c = Client()
        c.force_login(self.user_hr_no_branch)
        before = CertificateRequest.objects.count()
        r = c.post(self._create_url(), _guest_speaker_create_payload())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(CertificateRequest.objects.count(), before)
        self.assertContains(r, "no branch set", status_code=200)

    def test_superuser_create_requires_explicit_branch(self):
        c = Client()
        c.force_login(self.user_su)
        payload = _guest_speaker_create_payload()
        r = c.post(self._create_url(), payload)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(
            CertificateRequest.objects.filter(event_name="Branch test lecture").exists()
        )
        self.assertContains(r, "branch", status_code=200)

    def test_superuser_create_stores_selected_branch(self):
        c = Client()
        c.force_login(self.user_su)
        payload = _guest_speaker_create_payload(branch_snapshot=UtasBranch.SOHAR)
        r = c.post(self._create_url(), payload)
        self.assertEqual(r.status_code, 302)
        req = CertificateRequest.objects.order_by("-pk").first()
        self.assertEqual(req.branch_snapshot, UtasBranch.SOHAR)
        self.assertEqual(req.unit_snapshot, "")
        self.assertEqual(req.department_snapshot, "")

    def test_create_form_shows_branch_hint_for_non_superuser(self):
        c = Client()
        c.force_login(self.user_hr_nizwa)
        r = c.get(self._create_url())
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Nizwa")
        self.assertContains(r, "from your staff profile")

    def test_branch_shown_on_list_and_detail(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr_muscat,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Visible branch",
            event_date=date(2026, 4, 1),
            certificate_date=date(2026, 4, 10),
            lecture_or_topic_title="Topic",
        )
        CertificateRecipient.objects.create(request=req, full_name="R", display_order=0)

        c = Client()
        c.force_login(self.user_hr_muscat)
        list_resp = c.get(reverse("certificates:list"))
        self.assertContains(list_resp, "Muscat")
        detail_resp = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertContains(detail_resp, "Branch: Muscat")

    def test_legacy_blank_branch_request_detail_does_not_crash(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr_muscat,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot="",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Legacy blank branch",
            event_date=date(2026, 5, 1),
            certificate_date=date(2026, 5, 10),
            lecture_or_topic_title="Topic",
        )
        CertificateRecipient.objects.create(request=req, full_name="R", display_order=0)

        c = Client()
        c.force_login(self.user_hr_muscat)
        r = c.get(reverse("certificates:detail", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Branch: Muscat")

    def test_docx_template_files_unchanged(self):
        """BS-5A must not alter official template file mapping."""
        self.assertIn("guest_speaker", TEMPLATE_FILES)
        self.assertTrue(TEMPLATE_FILES["guest_speaker"].endswith(".docx"))


class CertificatesBranchScopeBS5BTests(TestCase):
    """BS-5B: branch-scoped visibility, review, dashboard, and DOCX access."""

    @classmethod
    def setUpTestData(cls):
        cls.role_hr, _ = Role.objects.get_or_create(key="HR", defaults={"name": "HR"})
        cls.role_hou, _ = Role.objects.get_or_create(key="HOU", defaults={"name": "Head of Unit"})
        cls.role_hod, _ = Role.objects.get_or_create(key="HOD", defaults={"name": "Head of Department"})

        def staff(username, email, role, branch):
            u = User.objects.create_user(username, email, "testpass123")
            StaffProfile.objects.create(
                user=u,
                name=username,
                email=email,
                role=role,
                unit=U,
                department=DEPT,
                branch=branch,
            )
            return u

        cls.user_hr_muscat = staff("bs5b_hr_m", "bs5b_hrm@example.com", cls.role_hr, UtasBranch.MUSCAT)
        cls.user_hr_nizwa = staff("bs5b_hr_n", "bs5b_hrn@example.com", cls.role_hr, UtasBranch.NIZWA)
        cls.user_hou_muscat = staff("bs5b_hou_m", "bs5b_houm@example.com", cls.role_hou, UtasBranch.MUSCAT)
        cls.user_hou_nizwa = staff("bs5b_hou_n", "bs5b_houn@example.com", cls.role_hou, UtasBranch.NIZWA)
        cls.user_hod_muscat = staff("bs5b_hod_m", "bs5b_hodm@example.com", cls.role_hod, UtasBranch.MUSCAT)
        cls.user_hod_nizwa = staff("bs5b_hod_n", "bs5b_hodn@example.com", cls.role_hod, UtasBranch.NIZWA)
        cls.user_su = User.objects.create_superuser("bs5b_su", "bs5b_su@example.com", "testpass123")

        ensure_saved_signature(cls.user_hou_muscat)
        ensure_saved_signature(cls.user_hod_muscat)

    def _make_request(self, *, created_by, branch, status, event_name="Branch scope event"):
        req = CertificateRequest.objects.create(
            created_by=created_by,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot=branch,
            status=status,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name=event_name,
            event_date=date(2026, 6, 1),
            certificate_date=date(2026, 6, 10),
            lecture_or_topic_title="Topic",
        )
        CertificateRecipient.objects.create(request=req, full_name="Recipient", display_order=0)
        return req

    def test_muscat_hou_cannot_list_or_view_nizwa_request_same_unit(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            event_name="Nizwa only",
        )
        c = Client()
        c.force_login(self.user_hou_muscat)
        self.assertNotContains(c.get(reverse("certificates:list")), req.reference_number)
        self.assertEqual(c.get(reverse("certificates:detail", args=[req.pk])).status_code, 403)

    def test_muscat_hod_cannot_list_or_view_nizwa_request_same_department(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            event_name="Nizwa HoD queue",
        )
        c = Client()
        c.force_login(self.user_hod_muscat)
        self.assertNotContains(c.get(reverse("certificates:list")), req.reference_number)
        self.assertEqual(c.get(reverse("certificates:detail", args=[req.pk])).status_code, 403)

    def test_same_branch_hou_hod_can_view_when_scope_matches(self):
        req_hou = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            event_name="Muscat HoU queue",
        )
        req_hod = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            event_name="Muscat HoD queue",
        )
        hou_c = Client()
        hou_c.force_login(self.user_hou_muscat)
        self.assertContains(hou_c.get(reverse("certificates:list")), req_hou.reference_number)
        self.assertEqual(hou_c.get(reverse("certificates:detail", args=[req_hou.pk])).status_code, 200)

        hod_c = Client()
        hod_c.force_login(self.user_hod_muscat)
        self.assertContains(hod_c.get(reverse("certificates:list")), req_hod.reference_number)
        self.assertEqual(hod_c.get(reverse("certificates:detail", args=[req_hod.pk])).status_code, 200)

    def test_legacy_blank_branch_hidden_from_hou_hod_queues(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr_muscat,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot="",
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Legacy blank",
            event_date=date(2026, 7, 1),
            certificate_date=date(2026, 7, 10),
            lecture_or_topic_title="Topic",
        )
        CertificateRecipient.objects.create(request=req, full_name="R", display_order=0)

        c = Client()
        c.force_login(self.user_hou_muscat)
        self.assertNotContains(c.get(reverse("certificates:list")), req.reference_number)
        self.assertEqual(c.get(reverse("certificates:detail", args=[req.pk])).status_code, 403)

    def test_owner_can_view_own_legacy_blank_branch_request(self):
        req = CertificateRequest.objects.create(
            created_by=self.user_hr_muscat,
            unit_snapshot=U,
            department_snapshot=DEPT,
            branch_snapshot="",
            status=CertificateRequest.Status.DRAFT,
            certificate_type=CertificateRequest.CertificateType.APPRECIATION,
            category=CertificateRequest.Category.GUEST_SPEAKER,
            event_name="Owner legacy",
            event_date=date(2026, 8, 1),
            certificate_date=date(2026, 8, 10),
            lecture_or_topic_title="Topic",
        )
        CertificateRecipient.objects.create(request=req, full_name="R", display_order=0)
        c = Client()
        c.force_login(self.user_hr_muscat)
        self.assertEqual(c.get(reverse("certificates:detail", args=[req.pk])).status_code, 200)

    def test_superuser_sees_cross_branch_request(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            event_name="Superuser cross-branch",
        )
        c = Client()
        c.force_login(self.user_su)
        self.assertContains(c.get(reverse("certificates:list")), req.reference_number)
        self.assertEqual(c.get(reverse("certificates:detail", args=[req.pk])).status_code, 200)

    def test_muscat_hou_cannot_approve_nizwa_request(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
        )
        c = Client()
        c.force_login(self.user_hou_muscat)
        self.assertEqual(c.post(reverse("certificates:hou_approve", args=[req.pk])).status_code, 403)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.SUBMITTED_TO_HOU)

    def test_muscat_hod_cannot_approve_nizwa_request(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
        )
        c = Client()
        c.force_login(self.user_hod_muscat)
        self.assertEqual(c.post(reverse("certificates:hod_approve", args=[req.pk])).status_code, 403)

    def test_same_branch_hou_hod_review_actions_still_work(self):
        req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
        )
        c = Client()
        c.force_login(self.user_hou_muscat)
        self.assertEqual(c.post(reverse("certificates:hou_approve", args=[req.pk])).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.HOU_APPROVED_PENDING_HOD)

        c.force_login(self.user_hod_muscat)
        self.assertEqual(c.post(reverse("certificates:hod_approve", args=[req.pk])).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, CertificateRequest.Status.COMPLETED)

    def test_hou_dashboard_items_branch_and_unit_scoped(self):
        muscat_req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            event_name="Muscat dashboard",
        )
        nizwa_req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            event_name="Nizwa dashboard",
        )
        from apps.certificates.policy import certificates_dashboard_attention_count, hou_submitted_dashboard_items

        c = Client()
        c.force_login(self.user_hou_muscat)
        r = c.get(reverse("dashboard_home"))
        self.assertContains(r, reverse("certificates:detail", args=[muscat_req.pk]))
        self.assertNotContains(r, reverse("certificates:detail", args=[nizwa_req.pk]))
        self.assertEqual(certificates_dashboard_attention_count(self.user_hou_muscat), 1)
        hou_items = hou_submitted_dashboard_items(self.user_hou_muscat)
        self.assertEqual(len(hou_items), 1)
        self.assertEqual(hou_items[0][1]["certificate_request"].pk, muscat_req.pk)

    def test_hod_dashboard_items_branch_and_department_scoped(self):
        muscat_req = self._make_request(
            created_by=self.user_hr_muscat,
            branch=UtasBranch.MUSCAT,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            event_name="Muscat HoD dash",
        )
        nizwa_req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.HOU_APPROVED_PENDING_HOD,
            event_name="Nizwa HoD dash",
        )
        from apps.certificates.policy import certificates_dashboard_attention_count, hod_pending_dashboard_items

        c = Client()
        c.force_login(self.user_hod_muscat)
        r = c.get(reverse("dashboard_home"))
        self.assertContains(r, reverse("certificates:detail", args=[muscat_req.pk]))
        self.assertNotContains(r, reverse("certificates:detail", args=[nizwa_req.pk]))
        self.assertEqual(certificates_dashboard_attention_count(self.user_hod_muscat), 1)
        hod_items = hod_pending_dashboard_items(self.user_hod_muscat)
        self.assertEqual(len(hod_items), 1)
        self.assertEqual(hod_items[0][1]["certificate_request"].pk, muscat_req.pk)

    def test_returned_requester_dashboard_preserves_owner_behavior(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.RETURNED_BY_HOU,
            event_name="Returned to Nizwa HR",
        )
        c = Client()
        c.force_login(self.user_hr_nizwa)
        r = c.get(reverse("dashboard_home"))
        self.assertContains(r, reverse("certificates:detail", args=[req.pk]))

    def test_cross_branch_hou_cannot_generate_preview_docx(self):
        import shutil
        import tempfile
        from pathlib import Path

        from django.test import override_settings

        from tests.test_certificates_phase3b_docx import _install_minimal_templates

        media_root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        _install_minimal_templates(media_root)
        with override_settings(MEDIA_ROOT=str(media_root)):
            req = self._make_request(
                created_by=self.user_hr_nizwa,
                branch=UtasBranch.NIZWA,
                status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            )
            c = Client()
            c.force_login(self.user_hou_muscat)
            self.assertEqual(
                c.post(reverse("certificates:preview_docx_generate", args=[req.pk])).status_code,
                403,
            )
            self.assertEqual(
                c.get(reverse("certificates:preview_docx_download", args=[req.pk])).status_code,
                403,
            )

    def test_same_branch_hou_preview_docx_still_works(self):
        import shutil
        import tempfile
        from pathlib import Path

        from django.test import override_settings

        from tests.test_certificates_phase3b_docx import _install_minimal_templates

        media_root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        _install_minimal_templates(media_root)
        with override_settings(MEDIA_ROOT=str(media_root)):
            req = self._make_request(
                created_by=self.user_hr_muscat,
                branch=UtasBranch.MUSCAT,
                status=CertificateRequest.Status.SUBMITTED_TO_HOU,
            )
            c = Client()
            c.force_login(self.user_hou_muscat)
            self.assertEqual(
                c.post(reverse("certificates:preview_docx_generate", args=[req.pk])).status_code,
                302,
            )

    def test_cross_branch_hod_cannot_download_final_docx(self):
        req = self._make_request(
            created_by=self.user_hr_nizwa,
            branch=UtasBranch.NIZWA,
            status=CertificateRequest.Status.COMPLETED,
        )
        c = Client()
        c.force_login(self.user_hod_muscat)
        self.assertEqual(
            c.get(reverse("certificates:final_docx_download", args=[req.pk])).status_code,
            403,
        )
