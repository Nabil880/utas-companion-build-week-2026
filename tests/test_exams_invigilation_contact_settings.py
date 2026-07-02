"""Tests for exam invigilation contact settings (INV-R2A / INV-R2B)."""

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Committee, CommitteeDefinition, CommitteeMembership, Role, StaffProfile
from apps.exams_invigilation.contact_settings import (
    archive_exam_contact_setting,
    create_or_update_exam_contact_setting,
    get_active_exam_contact_setting,
    get_manageable_contact_scope_for_user,
    user_can_manage_exam_contact_settings,
)
from apps.exam_moderation.exam_forms_services import (
    default_manual_fields,
    get_or_create_exam_forms_export,
)
from apps.exam_moderation.models import ExamModerationRequest
from apps.exams_invigilation.models import ExamInvigilationContactSetting
from apps.workflows.models import AuditLog

User = get_user_model()

SHARED_UNIT = "Computer Engineering"
SHARED_BRANCH = "Muscat"
OTHER_UNIT = "Mathematics Unit"
OTHER_BRANCH = "Sohar"
DEPT = "Engineering & Technology"


def _ensure_assessment_committee_definition() -> CommitteeDefinition:
    definition, _ = CommitteeDefinition.objects.get_or_create(
        key="ASSESSMENT_COMMITTEE",
        defaults={
            "display_name": "Assessment Committee",
            "definition_kind": CommitteeDefinition.KIND_COMMITTEE,
            "default_scope_level": "UNIT",
            "sort_order": 100,
        },
    )
    return definition


def _create_ac_head(username: str = "invig_contact_ac") -> User:
    role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    user = User.objects.create_user(username=username, email=f"{username}@example.com", password="testpass123")
    profile = StaffProfile.objects.create(
        user=user,
        name="AC Head",
        email=f"{username}@example.com",
        role=role,
        unit=SHARED_UNIT,
        department=DEPT,
        branch=SHARED_BRANCH,
    )
    definition = _ensure_assessment_committee_definition()
    committee, _ = Committee.objects.get_or_create(
        name="Assessment Committee",
        scope_level="UNIT",
        branch=SHARED_BRANCH,
        unit=SHARED_UNIT,
        department="",
        defaults={"definition": definition, "active": True},
    )
    if committee.definition_id is None:
        committee.definition = definition
        committee.save(update_fields=["definition"])
    CommitteeMembership.objects.get_or_create(
        committee=committee,
        staff_profile=profile,
        defaults={"role": "HEAD"},
    )
    return user


def _create_staff(username: str, *, unit: str = SHARED_UNIT, branch: str = SHARED_BRANCH) -> User:
    role, _ = Role.objects.get_or_create(key="LECTURER", defaults={"name": "Lecturer / Staff"})
    user = User.objects.create_user(username=username, email=f"{username}@example.com", password="testpass123")
    StaffProfile.objects.create(
        user=user,
        name="Staff",
        email=f"{username}@example.com",
        role=role,
        unit=unit,
        department=DEPT,
        branch=branch,
    )
    return user


class ExamInvigilationContactSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head()
        cls.staff = _create_staff("invig_contact_staff")
        cls.superuser = User.objects.create_superuser(
            username="invig_contact_su",
            email="invig_contact_su@example.com",
            password="testpass123",
        )

    def test_ac_head_manageable_scope(self):
        scope = get_manageable_contact_scope_for_user(self.ac_head)
        self.assertIsNotNone(scope)
        self.assertEqual(scope.branch, SHARED_BRANCH)
        self.assertEqual(scope.unit, SHARED_UNIT)

    def test_ac_head_can_create_own_scope_setting(self):
        setting = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            display_label="Clinic contact number",
            phone_number="+968 1234 5678",
        )
        self.assertTrue(setting.is_active)
        self.assertEqual(setting.phone_number, "+968 1234 5678")
        self.assertEqual(setting.created_by_id, self.ac_head.id)

    def test_ac_head_can_update_own_scope_setting(self):
        setting = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
            display_label="Emergency line",
            phone_number="9999",
        )
        updated = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
            display_label="Emergency line",
            phone_number="8888",
            setting_id=setting.pk,
        )
        self.assertEqual(updated.pk, setting.pk)
        self.assertEqual(updated.phone_number, "8888")

    def test_ac_head_cannot_manage_other_branch(self):
        with self.assertRaises(PermissionError):
            create_or_update_exam_contact_setting(
                user=self.ac_head,
                branch=OTHER_BRANCH,
                unit=SHARED_UNIT,
                department=DEPT,
                contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
                display_label="Clinic",
                phone_number="1111",
            )

    def test_ac_head_cannot_manage_other_unit(self):
        with self.assertRaises(PermissionError):
            create_or_update_exam_contact_setting(
                user=self.ac_head,
                branch=SHARED_BRANCH,
                unit=OTHER_UNIT,
                department=DEPT,
                contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
                display_label="Clinic",
                phone_number="1111",
            )

    def test_normal_staff_cannot_manage(self):
        self.assertFalse(
            user_can_manage_exam_contact_settings(self.staff, SHARED_BRANCH, SHARED_UNIT, DEPT)
        )
        with self.assertRaises(PermissionError):
            create_or_update_exam_contact_setting(
                user=self.staff,
                branch=SHARED_BRANCH,
                unit=SHARED_UNIT,
                department=DEPT,
                contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
                display_label="Clinic",
                phone_number="1111",
            )

    def test_superuser_can_manage_any_setting(self):
        setting = create_or_update_exam_contact_setting(
            user=self.superuser,
            branch=OTHER_BRANCH,
            unit=OTHER_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
            display_label="Exam office",
            phone_number="2222",
        )
        self.assertEqual(setting.branch, OTHER_BRANCH)

    def test_inactive_setting_not_returned_by_active_lookup(self):
        setting = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            display_label="Clinic",
            phone_number="3333",
        )
        archive_exam_contact_setting(setting, self.ac_head)
        self.assertIsNone(
            get_active_exam_contact_setting(
                SHARED_BRANCH,
                SHARED_UNIT,
                DEPT,
                ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            )
        )

    def test_active_uniqueness_prevents_duplicate_active_scope_type(self):
        create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_OTHER,
            display_label="Other",
            phone_number="4444",
        )
        with self.assertRaises(IntegrityError):
            ExamInvigilationContactSetting.objects.create(
                branch=SHARED_BRANCH,
                unit=SHARED_UNIT,
                department=DEPT,
                contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_OTHER,
                display_label="Duplicate",
                phone_number="5555",
                is_active=True,
            )

    def test_archiving_allows_new_active_setting(self):
        first = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
            display_label="Exam office",
            phone_number="6666",
        )
        archive_exam_contact_setting(first, self.ac_head)
        second = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
            display_label="Exam office",
            phone_number="7777",
        )
        active = get_active_exam_contact_setting(
            SHARED_BRANCH,
            SHARED_UNIT,
            DEPT,
            ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
        )
        self.assertEqual(active.pk, second.pk)
        self.assertEqual(active.phone_number, "7777")

    def test_audit_log_created_with_scope(self):
        setting = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            display_label="Clinic",
            phone_number="8888",
        )
        create_log = AuditLog.objects.filter(
            action="EXAM_CONTACT_SETTING_CREATED",
            entity_type="ExamInvigilationContactSetting",
            entity_id=str(setting.pk),
        ).first()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.scope_branch, SHARED_BRANCH)
        self.assertEqual(create_log.scope_unit, SHARED_UNIT)
        self.assertEqual(create_log.scope_department, DEPT)

        create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            display_label="Clinic",
            phone_number="9999",
            setting_id=setting.pk,
        )
        update_log = AuditLog.objects.filter(
            action="EXAM_CONTACT_SETTING_UPDATED",
            entity_type="ExamInvigilationContactSetting",
            entity_id=str(setting.pk),
        ).first()
        self.assertIsNotNone(update_log)

        archive_exam_contact_setting(setting, self.ac_head)
        archive_log = AuditLog.objects.filter(
            action="EXAM_CONTACT_SETTING_ARCHIVED",
            entity_type="ExamInvigilationContactSetting",
            entity_id=str(setting.pk),
        ).first()
        self.assertIsNotNone(archive_log)
        self.assertFalse(archive_log.after.get("is_active"))

    def test_exam_moderation_manual_fields_unchanged(self):
        owner = _create_staff("em_manual_owner")
        req = ExamModerationRequest.objects.create(
            created_by=owner,
            owner=owner,
            source_type="MANUAL",
            semester="2",
            academic_year="2025-26",
            unit="EECE",
            course_code="EGCO3120",
            course_title="Sample Course",
            template_used_for="FINAL",
            mid_sem_exam_marks=20,
            final_exam_marks=40,
            status="MODERATION_APPROVED",
            section_numbers_text="1",
        )
        export = get_or_create_exam_forms_export(req, user=owner)
        manual = default_manual_fields(req, export)
        self.assertIn("clinic_phone", manual)
        self.assertIn("college_emergency_phone", manual)
        self.assertEqual(manual.get("clinic_phone"), "")


def _contact_setting_form_data(**overrides):
    data = {
        "department": DEPT,
        "contact_type": ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
        "display_label": "Clinic contact number",
        "phone_number": "+968 1111 2222",
        "alternate_phone_number": "",
        "notes": "",
    }
    data.update(overrides)
    return data


class ExamInvigilationContactSettingsUiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ac_head = _create_ac_head("invig_contact_ui_ac")
        cls.staff = _create_staff("invig_contact_ui_staff")
        cls.superuser = User.objects.create_superuser(
            username="invig_contact_ui_su",
            email="invig_contact_ui_su@example.com",
            password="testpass123",
        )
        cls.other_setting = create_or_update_exam_contact_setting(
            user=cls.superuser,
            branch=OTHER_BRANCH,
            unit=OTHER_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            display_label="Other branch clinic",
            phone_number="0000",
        )

    def test_ac_head_sees_contact_settings_card_on_module_home(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Exam contact settings")
        self.assertContains(resp, reverse("exams_invigilation:exam_contact_settings_list"))

    def test_normal_staff_does_not_see_contact_settings_card(self):
        client = Client()
        client.force_login(self.staff)
        resp = client.get(reverse("exams_invigilation:home"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Manage exam contact settings")

    def test_ac_head_can_list_own_scope_settings(self):
        own = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
            display_label="Emergency contact number",
            phone_number="9999",
        )
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(reverse("exams_invigilation:exam_contact_settings_list"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, own.display_label)
        self.assertNotContains(resp, self.other_setting.display_label)

    def test_ac_head_cannot_access_other_branch_setting_edit(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.get(
            reverse("exams_invigilation:exam_contact_settings_edit", args=[self.other_setting.pk])
        )
        self.assertEqual(resp.status_code, 403)

    def test_ac_head_can_create_setting_for_own_scope(self):
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:exam_contact_settings_create"),
            _contact_setting_form_data(
                contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
                display_label="Exam office contact number",
                phone_number="7777",
            ),
        )
        self.assertEqual(resp.status_code, 302)
        setting = ExamInvigilationContactSetting.objects.get(
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EXAM_OFFICE,
            is_active=True,
        )
        self.assertEqual(setting.phone_number, "7777")

    def test_ac_head_create_uses_locked_scope_not_posted_branch(self):
        client = Client()
        client.force_login(self.ac_head)
        data = _contact_setting_form_data(
            branch=OTHER_BRANCH,
            unit=OTHER_UNIT,
            phone_number="1234",
        )
        resp = client.post(reverse("exams_invigilation:exam_contact_settings_create"), data)
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            ExamInvigilationContactSetting.objects.filter(
                branch=SHARED_BRANCH,
                unit=SHARED_UNIT,
                phone_number="1234",
            ).exists()
        )
        self.assertFalse(
            ExamInvigilationContactSetting.objects.filter(
                branch=OTHER_BRANCH,
                unit=OTHER_UNIT,
                phone_number="1234",
            ).exists()
        )

    def test_ac_head_can_edit_own_setting(self):
        setting = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_CLINIC,
            display_label="Clinic contact number",
            phone_number="1111",
        )
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:exam_contact_settings_edit", args=[setting.pk]),
            _contact_setting_form_data(
                phone_number="2222",
                is_active="on",
            ),
        )
        self.assertEqual(resp.status_code, 302)
        setting.refresh_from_db()
        self.assertEqual(setting.phone_number, "2222")

    def test_ac_head_can_archive_own_setting_via_view(self):
        setting = create_or_update_exam_contact_setting(
            user=self.ac_head,
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            department=DEPT,
            contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_OTHER,
            display_label="Other contact number",
            phone_number="3333",
        )
        client = Client()
        client.force_login(self.ac_head)
        resp = client.post(
            reverse("exams_invigilation:exam_contact_settings_archive", args=[setting.pk])
        )
        self.assertEqual(resp.status_code, 302)
        setting.refresh_from_db()
        self.assertFalse(setting.is_active)
        self.assertIsNone(
            get_active_exam_contact_setting(
                SHARED_BRANCH,
                SHARED_UNIT,
                DEPT,
                ExamInvigilationContactSetting.CONTACT_TYPE_OTHER,
            )
        )

    def test_superuser_can_manage_any_branch_unit(self):
        client = Client()
        client.force_login(self.superuser)
        resp = client.post(
            reverse("exams_invigilation:exam_contact_settings_create"),
            _contact_setting_form_data(
                branch=OTHER_BRANCH,
                unit=OTHER_UNIT,
                contact_type=ExamInvigilationContactSetting.CONTACT_TYPE_EMERGENCY,
                display_label="Emergency contact number",
                phone_number="8888",
            ),
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(
            ExamInvigilationContactSetting.objects.filter(
                branch=OTHER_BRANCH,
                unit=OTHER_UNIT,
                phone_number="8888",
                is_active=True,
            ).exists()
        )

    def test_normal_staff_denied_contact_settings_pages(self):
        client = Client()
        client.force_login(self.staff)
        for url_name in (
            "exams_invigilation:exam_contact_settings_list",
            "exams_invigilation:exam_contact_settings_create",
        ):
            resp = client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 403, url_name)

    def test_audit_log_created_via_ui_create_and_archive(self):
        client = Client()
        client.force_login(self.ac_head)
        before = AuditLog.objects.filter(action="EXAM_CONTACT_SETTING_CREATED").count()
        resp = client.post(
            reverse("exams_invigilation:exam_contact_settings_create"),
            _contact_setting_form_data(phone_number="5555"),
        )
        self.assertEqual(resp.status_code, 302)
        setting = ExamInvigilationContactSetting.objects.get(
            branch=SHARED_BRANCH,
            unit=SHARED_UNIT,
            phone_number="5555",
        )
        self.assertEqual(
            AuditLog.objects.filter(
                action="EXAM_CONTACT_SETTING_CREATED",
                entity_id=str(setting.pk),
            ).count(),
            1,
        )
        client.post(reverse("exams_invigilation:exam_contact_settings_archive", args=[setting.pk]))
        self.assertTrue(
            AuditLog.objects.filter(
                action="EXAM_CONTACT_SETTING_ARCHIVED",
                entity_id=str(setting.pk),
            ).exists()
        )
        self.assertGreater(
            AuditLog.objects.filter(action="EXAM_CONTACT_SETTING_CREATED").count(),
            before,
        )
