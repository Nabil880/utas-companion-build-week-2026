"""SPEC-LEAD RESET-B1: Manage Program Coordination (StaffProfile source of truth)."""

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile, UserRole
from apps.accounts.program_coordination import (
    build_coordination_warnings,
    staff_profiles_for_management_scope,
    update_staff_program_coordination_profile,
    user_can_manage_program_coordination_scope,
)
from apps.accounts.utas_branches import UtasBranch
from apps.catalog.models import Course
from apps.workflows.models import AuditLog

User = get_user_model()

UNIT = "Electrical, Electronics & Computer Engineering"
OTHER_UNIT = "Mechanical & Industrial Engineering"
SPEC = "Computer Engineering"
OTHER_SPEC = "Mechanical Engineering"
DEPT = "Engineering & Technology"
URL = reverse("manage_program_coordination")
HOME_URL = reverse("dashboard_home")


class ManageProgramCoordinationFixtures(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.role_pc, _ = Role.objects.get_or_create(
            key="PROGRAM_COORDINATOR", defaults={"name": "Program Coordinator"}
        )
        cls.role_deputy, _ = Role.objects.get_or_create(
            key="DEPUTY_PC", defaults={"name": "Deputy Program Coordinator"}
        )
        cls.role_hou, _ = Role.objects.get_or_create(
            key="HOU", defaults={"name": "Head of Unit"}
        )
        cls.role_lecturer, _ = Role.objects.get_or_create(
            key="LECTURER", defaults={"name": "Lecturer / Staff"}
        )

        cls.superuser = User.objects.create_superuser(
            username="mpc_super",
            email="mpc.super@example.com",
            password="pass",
        )
        cls.muscat_hou = User.objects.create_user(
            username="mpc_hou",
            email="mpc.hou@example.com",
            password="pass",
        )
        cls.blank_hou = User.objects.create_user(
            username="mpc_blank_hou",
            email="mpc.blank.hou@example.com",
            password="pass",
        )
        cls.sohar_hou = User.objects.create_user(
            username="mpc_sohar_hou",
            email="mpc.sohar.hou@example.com",
            password="pass",
        )
        cls.other_unit_hou = User.objects.create_user(
            username="mpc_other_hou",
            email="mpc.other.hou@example.com",
            password="pass",
        )
        cls.pc_user = User.objects.create_user(
            username="mpc_pc",
            email="mpc.pc@example.com",
            password="pass",
        )
        cls.deputy_user = User.objects.create_user(
            username="mpc_deputy",
            email="mpc.deputy@example.com",
            password="pass",
        )
        cls.lecturer_user = User.objects.create_user(
            username="mpc_lecturer",
            email="mpc.lecturer@example.com",
            password="pass",
        )
        cls.target_staff = User.objects.create_user(
            username="mpc_target",
            email="mpc.target@example.com",
            password="pass",
        )
        cls.inactive_staff = User.objects.create_user(
            username="mpc_inactive",
            email="mpc.inactive@example.com",
            password="pass",
            is_active=False,
        )
        cls.sohar_staff = User.objects.create_user(
            username="mpc_sohar",
            email="mpc.sohar@example.com",
            password="pass",
        )
        cls.wrong_unit_staff = User.objects.create_user(
            username="mpc_wrong_unit",
            email="mpc.wrong.unit@example.com",
            password="pass",
        )
        cls.eece_staff = User.objects.create_user(
            username="mpc_eece",
            email="mpc.eece@example.com",
            password="pass",
        )

        StaffProfile.objects.create(
            user=cls.muscat_hou,
            name="Muscat HoU",
            email=cls.muscat_hou.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        StaffProfile.objects.create(
            user=cls.blank_hou,
            name="Blank Spec HoU",
            email=cls.blank_hou.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization="",
        )
        StaffProfile.objects.create(
            user=cls.sohar_hou,
            name="Sohar HoU",
            email=cls.sohar_hou.email,
            role=cls.role_hou,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
        )
        StaffProfile.objects.create(
            user=cls.other_unit_hou,
            name="Other Unit HoU",
            email=cls.other_unit_hou.email,
            role=cls.role_hou,
            branch=UtasBranch.MUSCAT,
            unit=OTHER_UNIT,
        )
        StaffProfile.objects.create(
            user=cls.pc_user,
            name="Existing PC",
            email=cls.pc_user.email,
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.deputy_user,
            name="Existing Deputy",
            email=cls.deputy_user.email,
            role=cls.role_deputy,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.lecturer_user,
            name="Unit Lecturer",
            email=cls.lecturer_user.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=OTHER_SPEC,
        )
        StaffProfile.objects.create(
            user=cls.target_staff,
            name="Target Staff",
            email=cls.target_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=OTHER_SPEC,
        )
        StaffProfile.objects.create(
            user=cls.inactive_staff,
            name="Inactive Staff",
            email=cls.inactive_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.sohar_staff,
            name="Sohar Staff",
            email=cls.sohar_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.SOHAR,
            unit=UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.wrong_unit_staff,
            name="Wrong Unit Staff",
            email=cls.wrong_unit_staff.email,
            role=cls.role_lecturer,
            branch=UtasBranch.MUSCAT,
            unit=OTHER_UNIT,
            specialization=SPEC,
        )
        StaffProfile.objects.create(
            user=cls.eece_staff,
            name="Demo EECE Coordinator",
            email=cls.eece_staff.email,
            role=cls.role_pc,
            branch=UtasBranch.MUSCAT,
            unit="EECE",
            specialization=SPEC,
        )

        cls.course = Course.objects.create(
            code="MPC101",
            title="MPC Course",
            unit=UNIT,
            specialization=SPEC,
            department=DEPT,
            branch=UtasBranch.MUSCAT,
            active=True,
        )

        UserRole.objects.create(user=cls.target_staff, role=cls.role_lecturer)


class ManageProgramCoordinationPermissionTests(ManageProgramCoordinationFixtures):
    def test_hou_can_access_own_scope(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Scope")
        self.assertContains(response, "Muscat")

    def test_blank_spec_hou_can_access(self):
        self.client.force_login(self.blank_hou)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)

    def test_superuser_can_access(self):
        self.client.force_login(self.superuser)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)

    def test_lecturer_denied(self):
        self.client.force_login(self.lecturer_user)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 403)

    def test_pc_denied(self):
        self.client.force_login(self.pc_user)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 403)

    def test_deputy_denied(self):
        self.client.force_login(self.deputy_user)
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 403)

    def test_cross_branch_hou_cannot_manage_other_branch(self):
        self.assertFalse(
            user_can_manage_program_coordination_scope(
                self.sohar_hou, UtasBranch.MUSCAT, UNIT
            )
        )

    def test_wrong_unit_hou_cannot_manage_eece_unit(self):
        self.assertFalse(
            user_can_manage_program_coordination_scope(
                self.other_unit_hou, UtasBranch.MUSCAT, UNIT
            )
        )


class ManageProgramCoordinationDisplayTests(ManageProgramCoordinationFixtures):
    def test_lists_active_staff_in_scope(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL)
        self.assertContains(response, "Target Staff")
        self.assertContains(response, "Existing PC")

    def test_excludes_cross_branch_staff(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL)
        self.assertNotContains(response, "Sohar Staff")

    def test_excludes_wrong_unit_staff(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL)
        self.assertNotContains(response, "Wrong Unit Staff")

    def test_excludes_inactive_staff(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL)
        self.assertNotContains(response, "Inactive Staff")

    def test_eece_alias_staff_in_scope(self):
        profiles = staff_profiles_for_management_scope(UtasBranch.MUSCAT, UNIT)
        names = {p.name for p in profiles}
        self.assertIn("Demo EECE Coordinator", names)
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL)
        self.assertContains(response, "Demo EECE Coordinator")

    def test_search_filter(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL, {"q": "Target"})
        self.assertContains(response, "<td>Target Staff</td>")
        self.assertNotContains(response, "<td>Existing PC</td>")

    def test_specialization_filter(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL, {"specialization": OTHER_SPEC})
        self.assertContains(response, "<td>Target Staff</td>")
        self.assertNotContains(response, "<td>Existing PC</td>")

    def test_role_filter(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL, {"role": "PROGRAM_COORDINATOR"})
        self.assertContains(response, "<td>Existing PC</td>")
        self.assertNotContains(response, "<td>Target Staff</td>")


class ManageProgramCoordinationSaveTests(ManageProgramCoordinationFixtures):
    def _save_post(self, user, staff_user, **overrides):
        data = {
            "action": "update_staff",
            "staff_user_id": str(staff_user.id),
            "role_id": str(self.role_pc.id),
            "specialization": SPEC,
        }
        data.update(overrides)
        self.client.force_login(user)
        return self.client.post(URL, data)

    def test_hou_can_assign_program_coordinator(self):
        response = self._save_post(self.muscat_hou, self.target_staff)
        self.assertEqual(response.status_code, 302)
        profile = StaffProfile.objects.get(user=self.target_staff)
        self.assertEqual(profile.role_id, self.role_pc.id)
        self.assertEqual(profile.specialization, SPEC)

    def test_hou_can_assign_deputy_pc(self):
        response = self._save_post(
            self.muscat_hou,
            self.target_staff,
            role_id=str(self.role_deputy.id),
        )
        self.assertEqual(response.status_code, 302)
        profile = StaffProfile.objects.get(user=self.target_staff)
        self.assertEqual(profile.role_id, self.role_deputy.id)

    def test_branch_and_unit_unchanged_on_save(self):
        before = StaffProfile.objects.get(user=self.target_staff)
        old_branch, old_unit = before.branch, before.unit
        self._save_post(self.muscat_hou, self.target_staff)
        after = StaffProfile.objects.get(user=self.target_staff)
        self.assertEqual(after.branch, old_branch)
        self.assertEqual(after.unit, old_unit)

    def test_userrole_unchanged_on_save(self):
        self._save_post(self.muscat_hou, self.target_staff)
        self.assertTrue(
            UserRole.objects.filter(user=self.target_staff, role=self.role_lecturer).exists()
        )

    def test_cross_branch_save_rejected(self):
        self.client.force_login(self.sohar_hou)
        response = self.client.post(
            URL,
            {
                "action": "update_staff",
                "staff_user_id": str(self.target_staff.id),
                "role_id": str(self.role_pc.id),
                "specialization": SPEC,
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = StaffProfile.objects.get(user=self.target_staff)
        self.assertEqual(profile.role_id, self.role_lecturer.id)

    def test_wrong_unit_staff_save_rejected(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.post(
            URL,
            {
                "action": "update_staff",
                "staff_user_id": str(self.wrong_unit_staff.id),
                "role_id": str(self.role_pc.id),
                "specialization": SPEC,
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = StaffProfile.objects.get(user=self.wrong_unit_staff)
        self.assertEqual(profile.role_id, self.role_lecturer.id)

    def test_invalid_role_rejected(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.post(
            URL,
            {
                "action": "update_staff",
                "staff_user_id": str(self.target_staff.id),
                "role_id": "999999",
                "specialization": SPEC,
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = StaffProfile.objects.get(user=self.target_staff)
        self.assertEqual(profile.role_id, self.role_lecturer.id)

    def test_invalid_specialization_rejected(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.post(
            URL,
            {
                "action": "update_staff",
                "staff_user_id": str(self.target_staff.id),
                "role_id": str(self.role_pc.id),
                "specialization": "Not A Real Specialization",
            },
        )
        self.assertEqual(response.status_code, 302)
        profile = StaffProfile.objects.get(user=self.target_staff)
        self.assertEqual(profile.specialization, OTHER_SPEC)

    def test_no_auto_demotion_of_existing_pc(self):
        self._save_post(self.muscat_hou, self.target_staff)
        existing = StaffProfile.objects.get(user=self.pc_user)
        self.assertEqual(existing.role_id, self.role_pc.id)


class ManageProgramCoordinationWarningTests(ManageProgramCoordinationFixtures):
    def test_duplicate_pc_warning(self):
        warnings = build_coordination_warnings(UtasBranch.MUSCAT, UNIT)
        messages = [w.message for w in warnings]
        self.assertTrue(any("Multiple Program Coordinators" in msg for msg in messages))

    def test_missing_deputy_warning(self):
        StaffProfile.objects.filter(user=self.deputy_user).update(specialization=OTHER_SPEC)
        warnings = build_coordination_warnings(UtasBranch.MUSCAT, UNIT)
        messages = [w.message for w in warnings]
        self.assertTrue(any("No Deputy Program Coordinator assigned for Computer Engineering" in msg for msg in messages))

    def test_missing_pc_warning_for_catalog_only_spec(self):
        Course.objects.create(
            code="MPC202",
            title="Telecom",
            unit=UNIT,
            specialization="Telecommunications Engineering",
            department=DEPT,
            branch=UtasBranch.MUSCAT,
            active=True,
        )
        warnings = build_coordination_warnings(UtasBranch.MUSCAT, UNIT)
        messages = [w.message for w in warnings]
        self.assertTrue(
            any("No Program Coordinator assigned for Telecommunications Engineering" in msg for msg in messages)
        )

    def test_warnings_on_page(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(URL)
        self.assertContains(response, "Coverage notes")
        self.assertContains(response, "Multiple Program Coordinators")


class ManageProgramCoordinationAuditTests(ManageProgramCoordinationFixtures):
    def test_role_change_audit_created(self):
        profile = StaffProfile.objects.get(user=self.target_staff)
        update_staff_program_coordination_profile(
            actor=self.muscat_hou,
            staff_profile=profile,
            role=self.role_pc,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        log = AuditLog.objects.filter(action="STAFF_PROFILE_ROLE_UPDATED_BY_HOU").latest("pk")
        self.assertEqual(log.entity_id, str(profile.pk))
        self.assertEqual(log.after["staff_user_id"], self.target_staff.id)
        self.assertEqual(log.after["new_role_id"], self.role_pc.id)
        self.assertNotIn("student", str(log.after).lower())

    def test_specialization_change_audit_created(self):
        profile = StaffProfile.objects.get(user=self.target_staff)
        update_staff_program_coordination_profile(
            actor=self.muscat_hou,
            staff_profile=profile,
            role=self.role_lecturer,
            specialization=SPEC,
            branch=UtasBranch.MUSCAT,
            unit=UNIT,
        )
        self.assertTrue(
            AuditLog.objects.filter(action="STAFF_PROFILE_SPECIALIZATION_UPDATED_BY_HOU").exists()
        )


class ManageProgramCoordinationDashboardTests(ManageProgramCoordinationFixtures):
    def test_hou_sees_dashboard_card(self):
        self.client.force_login(self.muscat_hou)
        response = self.client.get(HOME_URL)
        self.assertContains(response, "Manage Program Coordination")

    def test_lecturer_does_not_see_card(self):
        self.client.force_login(self.lecturer_user)
        response = self.client.get(HOME_URL)
        self.assertNotContains(response, "Manage Program Coordination")

    def test_pc_does_not_see_card(self):
        self.client.force_login(self.pc_user)
        response = self.client.get(HOME_URL)
        self.assertNotContains(response, "Manage Program Coordination")

    def test_superuser_sees_card(self):
        self.client.force_login(self.superuser)
        response = self.client.get(HOME_URL)
        self.assertContains(response, "Manage Program Coordination")
