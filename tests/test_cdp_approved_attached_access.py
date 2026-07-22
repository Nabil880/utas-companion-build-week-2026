from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.cdp_builder.models import CDPDocument, CDPSignOff

User = get_user_model()


class CdpApprovedAttachedAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            username="cdp_attached_owner",
            email="attached.owner@example.com",
            password="pass-attached-owner",
        )
        cls.scheduled = User.objects.create_user(
            username="cdp_scheduled_lecturer",
            email="scheduled.lecturer@example.com",
            password="pass-scheduled",
        )
        cls.signer = User.objects.create_user(
            username="cdp_signature_staff",
            email="signature.staff@example.com",
            password="pass-signer",
        )
        cls.outsider = User.objects.create_user(
            username="cdp_attached_outsider",
            email="attached.outsider@example.com",
            password="pass-outsider",
        )
        cls.faculty_only_no_schedule = User.objects.create_user(
            username="cdp_faculty_no_schedule",
            email="faculty.noschedule@example.com",
            password="pass-noschedule",
        )
        cls.approved_doc = CDPDocument.objects.create(
            owner=cls.owner,
            course_code="EGCO4200",
            course_title="Attached Access Course",
            semester="Spring",
            academic_year="2025-26",
            status="APPROVED",
            data={
                "faculty": [
                    {"name": "Owner", "email": cls.owner.email},
                    {
                        "name": "Scheduled Lecturer",
                        "email": cls.scheduled.email,
                        "schedule": [{"section": "02", "days": "Mon/Wed", "time": "09:00"}],
                    },
                    {
                        "name": "Faculty No Schedule",
                        "email": cls.faculty_only_no_schedule.email,
                    },
                ],
                "prepared_by": [
                    {
                        "staff_user_id": str(cls.signer.id),
                        "staff_name": "Lab Instructor",
                        "branch": "Muscat",
                    }
                ],
            },
        )

    def test_scheduled_lecturer_sees_approved_cdp_in_my_cdps(self):
        self.client.login(username="cdp_scheduled_lecturer", password="pass-scheduled")
        response = self.client.get(reverse("cdp_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.approved_doc.course_code)
        self.assertContains(response, "View only")

    def test_signature_staff_sees_approved_cdp_in_my_cdps(self):
        self.client.login(username="cdp_signature_staff", password="pass-signer")
        response = self.client.get(reverse("cdp_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.approved_doc.course_code)
        self.assertContains(response, reverse("cdp_preview", args=[self.approved_doc.id]))

    def test_faculty_without_schedule_not_in_my_cdps(self):
        self.client.login(username="cdp_faculty_no_schedule", password="pass-noschedule")
        response = self.client.get(reverse("cdp_list"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.approved_doc.course_code)

    def test_scheduled_lecturer_can_preview_approved_cdp(self):
        self.client.login(username="cdp_scheduled_lecturer", password="pass-scheduled")
        response = self.client.get(reverse("cdp_preview", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Download CDP")

    def test_preview_lists_preparer_before_additional_signers(self):
        self.client.login(username="cdp_signature_staff", password="pass-signer")
        response = self.client.get(reverse("cdp_preview", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("11) Prepared &amp; Agreed By", html)
        preparer_pos = html.find("cdp_attached_owner")
        additional_pos = html.find("Lab Instructor")
        self.assertGreater(preparer_pos, 0)
        self.assertGreater(additional_pos, 0)
        self.assertLess(
            preparer_pos,
            additional_pos,
            "Preparer / course coordinator must appear above additional signers.",
        )

    def test_signature_staff_can_preview_approved_cdp(self):
        self.client.login(username="cdp_signature_staff", password="pass-signer")
        response = self.client.get(reverse("cdp_preview", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Download CDP")

    @patch("apps.cdp_builder.views.build_cdp_docx", return_value=b"fake-docx-bytes")
    def test_scheduled_lecturer_can_download_approved_docx(self, _mock_docx):
        self.client.login(username="cdp_scheduled_lecturer", password="pass-scheduled")
        response = self.client.get(reverse("cdp_export_docx", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    @patch("apps.cdp_builder.views.build_cdp_docx", return_value=b"fake-docx-bytes")
    def test_signature_staff_can_download_approved_docx(self, _mock_docx):
        self.client.login(username="cdp_signature_staff", password="pass-signer")
        response = self.client.get(reverse("cdp_export_docx", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)

    def test_attached_staff_cannot_edit_approved_cdp(self):
        self.client.login(username="cdp_scheduled_lecturer", password="pass-scheduled")
        response = self.client.get(reverse("cdp_edit", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 404)

    def test_attached_staff_cannot_submit_or_delete_approved_cdp(self):
        self.client.login(username="cdp_signature_staff", password="pass-signer")
        submit = self.client.post(reverse("cdp_submit", args=[self.approved_doc.id]))
        self.assertEqual(submit.status_code, 404)
        delete = self.client.post(reverse("cdp_delete", args=[self.approved_doc.id]))
        self.assertEqual(delete.status_code, 404)

    def test_outsider_cannot_preview_or_download(self):
        self.client.login(username="cdp_attached_outsider", password="pass-outsider")
        self.assertEqual(
            self.client.get(reverse("cdp_preview", args=[self.approved_doc.id])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("cdp_export_docx", args=[self.approved_doc.id])).status_code,
            404,
        )

    def test_outsider_cannot_download_approved_json(self):
        self.client.login(username="cdp_attached_outsider", password="pass-outsider")
        response = self.client.get(reverse("cdp_export_approved_json", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 404)

    @patch("apps.cdp_builder.views.build_cdp_docx", return_value=b"fake-docx-bytes")
    def test_owner_can_still_download_approved_docx(self, _mock_docx):
        self.client.login(username="cdp_attached_owner", password="pass-attached-owner")
        response = self.client.get(reverse("cdp_export_docx", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)

    def test_draft_json_remains_owner_only(self):
        draft = CDPDocument.objects.create(
            owner=self.owner,
            course_code="DRAFT1",
            course_title="Draft",
            semester="Spring",
            academic_year="2025-26",
            status="DRAFT",
            data={},
        )
        self.client.login(username="cdp_scheduled_lecturer", password="pass-scheduled")
        self.assertEqual(
            self.client.get(reverse("cdp_export_draft_json", args=[draft.id])).status_code,
            404,
        )

    def test_signoff_assignee_preview_still_works_before_approval(self):
        in_signoff = CDPDocument.objects.create(
            owner=self.owner,
            course_code="SIGN1",
            course_title="In Signoff",
            semester="Spring",
            academic_year="2025-26",
            status="IN_SIGNOFF",
            data={"prepared_by": []},
        )
        CDPSignOff.objects.create(
            cdp_document=in_signoff,
            signoff_key="PREPARED_BY_2",
            assigned_to=self.signer,
            status="PENDING",
        )
        self.client.login(username="cdp_signature_staff", password="pass-signer")
        response = self.client.get(reverse("cdp_preview", args=[in_signoff.id]))
        self.assertEqual(response.status_code, 200)

    @patch("apps.cdp_builder.views.build_cdp_docx", return_value=b"fake-docx-bytes")
    def test_scheduled_lecturer_can_download_approved_json(self, _mock_docx):
        self.client.login(username="cdp_scheduled_lecturer", password="pass-scheduled")
        response = self.client.get(reverse("cdp_export_approved_json", args=[self.approved_doc.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")

    def test_signature_staff_cannot_start_course_grade_analysis(self):
        from apps.final_results.models import FinalResultsOffering

        self.client.login(username="cdp_signature_staff", password="pass-signer")
        response = self.client.post(
            reverse("final_results_offering_new"),
            {"source_approved_cdp": self.approved_doc.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(FinalResultsOffering.objects.filter(created_by=self.signer).exists())
