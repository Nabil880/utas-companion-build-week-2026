"""
Step 5 Moderation Form — moderator checklist, remarks, signature; role/state enforcement.
"""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import StaffProfile
from apps.accounts.utas_branches import UtasBranch
from apps.exam_moderation.models import ExamModerationRequest
from apps.exam_moderation.step5_moderator import MODERATION_FORM_CHECKLIST_KEYS
from apps.workflows.models import WorkflowInstance

User = get_user_model()

MIN_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _minimal_step5_post(sign=False):
    d = {
        "moderation_form_moderator_remarks": "Step 5 remarks text.",
    }
    if sign:
        d["signature_data"] = "data:image/png;base64," + MIN_PNG_B64
    return d


def _all_yes_moderator_checklist():
    return {f"mf5_ck_{k}": "YES" for k in MODERATION_FORM_CHECKLIST_KEYS}


class ExamModerationStep5ModeratorCompletionTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=False)
        self.owner = User.objects.create_user(
            username="s5m_owner",
            email="s5m_owner@example.com",
            password="pw-s5m",
        )
        StaffProfile.objects.create(
            user=self.owner,
            name="Owner",
            email=self.owner.email,
            branch=UtasBranch.MUSCAT,
        )
        self.pc = User.objects.create_user(
            username="s5m_pc",
            email="s5m_pc@example.com",
            password="pw-s5m",
        )
        StaffProfile.objects.create(
            user=self.pc,
            name="PC",
            email=self.pc.email,
            branch=UtasBranch.MUSCAT,
        )
        self.moderator = User.objects.create_user(
            username="s5m_mod",
            email="s5m_mod@example.com",
            password="pw-s5m",
        )
        StaffProfile.objects.create(
            user=self.moderator,
            name="Mod",
            email=self.moderator.email,
            branch=UtasBranch.MUSCAT,
        )

    def _mod_assigned_request(self):
        wf = WorkflowInstance.objects.create(
            workflow_type="EXAM_MODERATION",
            status="IN_PROGRESS",
            context={},
            created_by=self.owner,
        )
        return ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="S5MOD",
            course_title="Mod Step5",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATOR_ASSIGNED",
            workflow=wf,
            moderator=self.moderator,
            course_outcomes_complete=True,
            mapping_matrix_complete=True,
            tos_generated_ok=True,
        )

    def test_moderator_can_save_step5(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_mod", password="pw-s5m")
        r = self.client.post(
            reverse("exam_moderation_moderator_step5_save", args=[req.pk]),
            _minimal_step5_post(sign=False),
        )
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.moderation_form_moderator_remarks, "Step 5 remarks text.")

    def test_moderator_can_sign_step5_and_signature_rendered(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_mod", password="pw-s5m")
        r = self.client.post(
            reverse("exam_moderation_moderator_step5_sign", args=[req.pk]),
            _minimal_step5_post(sign=True),
        )
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertIsNotNone(req.moderation_form_moderator_signature_id)
        self.assertIsNotNone(req.moderation_form_moderator_signed_at)
        r2 = self.client.get(reverse("exam_moderation_moderator_view", args=[req.pk]))
        self.assertEqual(r2.status_code, 200)
        self.assertIn('alt="Moderator Step 5 signature"', r2.content.decode())

    def test_owner_cannot_post_step5_save(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_owner", password="pw-s5m")
        r = self.client.post(
            reverse("exam_moderation_moderator_step5_save", args=[req.pk]),
            _minimal_step5_post(sign=False),
        )
        self.assertEqual(r.status_code, 403)

    def test_pc_cannot_post_step5_save(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_pc", password="pw-s5m")
        r = self.client.post(
            reverse("exam_moderation_moderator_step5_save", args=[req.pk]),
            _minimal_step5_post(sign=False),
        )
        self.assertEqual(r.status_code, 403)

    def test_wrong_user_cannot_post_step5(self):
        req = self._mod_assigned_request()
        other = User.objects.create_user(
            username="s5m_other",
            email="s5m_other@example.com",
            password="pw-s5m",
        )
        StaffProfile.objects.create(
            user=other,
            name="O",
            email=other.email,
            branch=UtasBranch.MUSCAT,
        )
        self.client.login(username="s5m_other", password="pw-s5m")
        r = self.client.post(
            reverse("exam_moderation_moderator_step5_save", args=[req.pk]),
            _minimal_step5_post(sign=False),
        )
        self.assertEqual(r.status_code, 403)

    def test_save_blocked_after_sign(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_mod", password="pw-s5m")
        self.client.post(
            reverse("exam_moderation_moderator_step5_sign", args=[req.pk]),
            _minimal_step5_post(sign=True),
        )
        r = self.client.post(
            reverse("exam_moderation_moderator_step5_save", args=[req.pk]),
            {
                "moderation_form_moderator_remarks": "changed",
            },
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "locked", status_code=200)
        req.refresh_from_db()
        self.assertEqual(req.moderation_form_moderator_remarks, "Step 5 remarks text.")

    def test_return_to_lecturer_preserves_step5_moderator_data(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_mod", password="pw-s5m")
        page = self.client.get(reverse("exam_moderation_moderator_view", args=[req.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'id="moderator-step5-return-form"', status_code=200)
        self.assertContains(page, f'name="mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[0]}"', status_code=200)
        self.assertContains(page, 'value="return_to_lecturer"', status_code=200)
        post = {
            "action": "return_to_lecturer",
            "remarks": "Check the checklist",
            f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[0]}": "NO",
            f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[1]}": "YES",
            f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[2]}": "YES",
            f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[3]}": "YES",
            f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[4]}": "YES",
            f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[5]}": "YES",
            f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[6]}": "NO",
        }
        r = self.client.post(
            reverse("exam_moderation_moderator_return_to_lecturer", args=[req.pk]),
            post,
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(
            r,
            "Please complete at least one moderator checklist item before returning the moderation request.",
        )
        req.refresh_from_db()
        self.assertEqual(req.status, "RETURNED_FOR_REVISION")
        self.assertEqual(req.moderation_form_moderator_remarks, "Check the checklist")
        self.assertEqual(req.moderation_form_moderator_checklist[MODERATION_FORM_CHECKLIST_KEYS[0]], "NO")
        self.assertEqual(req.moderation_form_moderator_checklist[MODERATION_FORM_CHECKLIST_KEYS[1]], "YES")
        self.assertEqual(req.moderation_form_moderator_checklist[MODERATION_FORM_CHECKLIST_KEYS[6]], "NO")

        self.client.login(username="s5m_owner", password="pw-s5m")
        r_owner = self.client.get(reverse("exam_moderation_edit", args=[req.pk]))
        self.assertEqual(r_owner.status_code, 200)
        self.assertContains(r_owner, "Moderator checklist", status_code=200)
        self.assertContains(r_owner, "Answer: <strong>No</strong>", html=True, status_code=200)
        self.assertContains(r_owner, "Check the checklist", status_code=200)
        self.assertNotContains(r_owner, 'name="mf5_ck_', status_code=200)

    def test_return_to_lecturer_requires_remarks(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_mod", password="pw-s5m")
        r = self.client.post(
            reverse("exam_moderation_moderator_return_to_lecturer", args=[req.pk]),
            {f"mf5_ck_{MODERATION_FORM_CHECKLIST_KEYS[0]}": "NO", "remarks": "   "},
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Please enter return remarks before returning the moderation request.")

    def test_return_to_lecturer_requires_at_least_one_checklist_answer(self):
        req = self._mod_assigned_request()
        self.client.login(username="s5m_mod", password="pw-s5m")
        r = self.client.post(
            reverse("exam_moderation_moderator_return_to_lecturer", args=[req.pk]),
            {"remarks": "Please revise"},
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(
            r,
            "Please complete at least one moderator checklist item before returning the moderation request.",
        )

    def test_moderator_package_sign_routes_directly_to_pc(self):
        req = self._mod_assigned_request()
        req.section_numbers_text = "1, 2"
        req.date_of_examination = "2026-10-10"
        req.tos_generated_ok = True
        req.tos_prepared_by_signature = req.moderation_form_moderator_signature
        req.save()
        from apps.artifacts.models import Artifact
        from django.core.files.base import ContentFile
        import base64

        prep = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="prep.png"),
            original_name="prep.png",
        )
        req.tos_prepared_by_signature = prep
        req.save(update_fields=["tos_prepared_by_signature"])
        self.client.login(username="s5m_mod", password="pw-s5m")
        post = _minimal_step5_post(sign=True)
        post.update(_all_yes_moderator_checklist())
        r = self.client.post(reverse("exam_moderation_moderator_sign_package", args=[req.pk]), post)
        self.assertEqual(r.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.status, "SUBMITTED_TO_PROGRAM_COORDINATOR")

    def test_moderator_package_sign_requires_all_yes(self):
        req = self._mod_assigned_request()
        req.section_numbers_text = "1"
        req.date_of_examination = "2026-10-10"
        req.tos_generated_ok = True
        req.save(update_fields=["section_numbers_text", "date_of_examination", "tos_generated_ok"])
        from apps.artifacts.models import Artifact
        from django.core.files.base import ContentFile
        import base64

        prep = Artifact.objects.create(
            artifact_type="TOS_PREPARED_BY_SIGNATURE",
            workflow=None,
            uploaded_by=self.owner,
            file=ContentFile(base64.b64decode(MIN_PNG_B64), name="prep.png"),
            original_name="prep.png",
        )
        req.tos_prepared_by_signature = prep
        req.save(update_fields=["tos_prepared_by_signature"])
        self.client.login(username="s5m_mod", password="pw-s5m")
        post = _minimal_step5_post(sign=True)
        post.update(_all_yes_moderator_checklist())
        first_key = MODERATION_FORM_CHECKLIST_KEYS[0]
        post[f"mf5_ck_{first_key}"] = "NO"
        r = self.client.post(
            reverse("exam_moderation_moderator_sign_package", args=[req.pk]),
            post,
            follow=True,
        )
        self.assertEqual(r.status_code, 200)
        self.assertContains(
            r,
            "All required moderator checklist items must be marked Yes before signing and submitting to the Program Coordinator.",
        )

    def test_pc_review_shows_pc_placeholder_not_moderator_editor(self):
        req = self._mod_assigned_request()
        req.moderation_form_moderator_remarks = "Note"
        req.moderation_form_moderator_checklist = {"content_aligned": True}
        req.save()
        self.client.login(username="s5m_pc", password="pw-s5m")
        r = self.client.get(reverse("exam_moderation_review", args=[req.pk]))
        self.assertEqual(r.status_code, 200)
        c = r.content.decode()
        self.assertIn("Program Coordinator — Moderation Form", c)
        self.assertNotIn("mf5-signature-canvas", c)

    def test_foundation_date_of_examination_post_still_works(self):
        from apps.exam_moderation.models import ExamModerationCLO, ExamModerationMappingRow

        req = ExamModerationRequest.objects.create(
            created_by=self.owner,
            owner=self.owner,
            program_coordinator=self.pc,
            source_type="MANUAL",
            semester="S1",
            academic_year="2026-27",
            unit="U",
            course_code="FND",
            course_title="Foundation",
            template_used_for="MID",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="DRAFT",
        )
        ExamModerationCLO.objects.create(
            request=req,
            clo_no="1",
            clo_text="x",
            contact_hours=1,
            included_for="MID_AND_FINAL",
            sort_order=0,
        )
        ExamModerationMappingRow.objects.create(
            request=req,
            sort_order=0,
            question_type="MCQ_TF_MATCHING",
            section_label="Section A",
            question_no="1",
            clo_no="CLO1",
            cognitive_level="REMEMBER",
            marks=5,
        )
        self.client.login(username="s5m_owner", password="pw-s5m")
        post_data = {
            "semester": "S1",
            "academic_year": "2026-27",
            "unit": "U",
            "course_code": "FND",
            "course_title": "Foundation",
            "nature_of_course": "Theory with Lab",
            "level": "",
            "specialization": "",
            "template_used_for": "MID",
            "mid_sem_exam_marks": "20",
            "final_exam_marks": "40",
            "date_of_examination": "2026-09-01",
            "section_numbers_text": "",
            "clos-0-clo_no": "1",
            "clos-0-clo_text": "x",
            "clos-0-contact_hours": "1",
            "clos-0-included_for": "MID_AND_FINAL",
            "mm-mcq-0-question_no": "1",
            "mm-mcq-0-clo_no": "CLO1",
            "mm-mcq-0-cognitive_level": "REMEMBER",
            "mm-mcq-0-marks": "5",
        }
        for i in range(1, 10):
            post_data[f"clos-{i}-clo_no"] = ""
            post_data[f"clos-{i}-clo_text"] = ""
            post_data[f"clos-{i}-contact_hours"] = ""
            post_data[f"clos-{i}-included_for"] = "MID_AND_FINAL"
        for group in ("short", "long"):
            post_data[f"mm-{group}-0-question_no"] = ""
            post_data[f"mm-{group}-0-clo_no"] = ""
            post_data[f"mm-{group}-0-cognitive_level"] = ""
            post_data[f"mm-{group}-0-marks"] = ""
        r = self.client.post(reverse("exam_moderation_edit", args=[req.pk]), post_data)
        self.assertEqual(r.status_code, 200)
        req.refresh_from_db()
        self.assertEqual(str(req.date_of_examination), "2026-09-01")
