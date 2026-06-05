from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import Role, StaffProfile
from apps.advising.models import (
    CourseAdvisingMeta,
    CurriculumPlan,
    CurriculumPlanCourse,
    PolicyPack,
    PolicyPackVersion,
    RuleAuditLog,
    RuleDefinition,
    RuleValue,
)
from apps.advising.policy_registry import DEFAULT_POLICY_PACK_CODE
from apps.advising.policy_services import clone_policy_version, get_active_policy_version, get_active_rule_values, get_curriculum_plan, publish_policy_version
from apps.catalog.models import Course


User = get_user_model()


class AdvisingPolicyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        admin_role = Role.objects.create(key="ADMIN", name="Admin")
        cls.manager = User.objects.create_user(
            username="advising_admin",
            password="pass1234",
            email="admin@example.com",
            first_name="Policy",
            last_name="Manager",
        )
        StaffProfile.objects.create(
            user=cls.manager,
            name="Policy Manager",
            email=cls.manager.email,
            role=admin_role,
            branch="MUSCAT",
            unit="EECE",
        )
        cls.superuser = User.objects.create_superuser(
            username="superadmin",
            password="pass1234",
            email="superadmin@example.com",
        )

    def test_seeded_policy_pack_exists_with_active_published_version(self):
        pack = PolicyPack.objects.get(code=DEFAULT_POLICY_PACK_CODE)
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        self.assertEqual(pack.name, "UTAS Academic Advising Policy")
        self.assertIsNotNone(active_version)
        self.assertEqual(active_version.status, PolicyPackVersion.STATUS_PUBLISHED)
        self.assertTrue(active_version.is_active)
        self.assertGreater(active_version.rule_values.count(), 0)
        self.assertGreater(active_version.rule_values.filter(needs_review=True).count(), 0)

    def test_english_progression_group_seeds_three_level_aware_rows(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        values = list(
            active_version.rule_values.filter(
                rule_definition__group__code="english_progression"
            ).order_by("display_order", "id")
        )

        self.assertEqual(len(values), 3)
        self.assertEqual([value.display_order for value in values], [1, 2, 3])
        self.assertEqual(values[0].json_value["scope_label"], "Diploma to Advanced Diploma")
        self.assertEqual(values[0].json_value["minimum_earned_credit_hours"], 60)
        self.assertEqual(str(values[0].json_value["minimum_gpa"]), "2.5")
        self.assertEqual(values[0].json_value["rule_kind"], "progression")
        self.assertEqual(values[1].json_value["scope_label"], "Advanced Diploma to Bachelor")
        self.assertEqual(values[1].json_value["minimum_earned_credit_hours"], 90)
        self.assertEqual(str(values[1].json_value["minimum_gpa"]), "2.75")
        self.assertEqual(values[2].json_value["scope_label"], "Bachelor completion")
        self.assertEqual(values[2].json_value["rule_kind"], "completion")
        self.assertEqual(values[2].json_value["minimum_earned_credit_hours"], 120)
        self.assertEqual(str(values[2].json_value["minimum_gpa"]), "2.0")
        self.assertFalse(values[2].json_value["english_required"])
        self.assertEqual(values[2].json_value["english_requirement_type"], "none")
        self.assertEqual(values[2].json_value["english_operator"], "NONE")
        self.assertFalse(values[2].needs_review)

    def test_generic_general_progression_placeholder_is_not_left_in_group(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        self.assertFalse(
            active_version.rule_values.filter(
                rule_definition__group__code="english_progression",
                scope_value="General progression",
            ).exists()
        )

    def test_clone_policy_version_creates_draft_copy(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        cloned = clone_policy_version(source_version=active_version, actor=self.manager, notes="Registrar review draft")

        self.assertEqual(cloned.status, PolicyPackVersion.STATUS_DRAFT)
        self.assertEqual(cloned.cloned_from, active_version)
        self.assertEqual(cloned.rule_values.count(), active_version.rule_values.count())
        self.assertTrue(
            RuleAuditLog.objects.filter(
                policy_version=cloned,
                action=RuleAuditLog.ACTION_CLONED,
            ).exists()
        )

    def test_publish_policy_version_keeps_one_active_published_version(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        cloned = clone_policy_version(source_version=active_version, actor=self.manager, notes="Publishable draft")

        publish_policy_version(version=cloned, actor=self.manager)

        active_versions = PolicyPackVersion.objects.filter(
            policy_pack=active_version.policy_pack,
            status=PolicyPackVersion.STATUS_PUBLISHED,
            is_active=True,
        )
        active_version.refresh_from_db()
        self.assertEqual(active_versions.count(), 1)
        self.assertEqual(active_versions.first(), cloned)
        self.assertEqual(active_version.status, PolicyPackVersion.STATUS_ARCHIVED)
        self.assertFalse(active_version.is_active)

    def test_get_active_rule_values_returns_seeded_group_rows(self):
        values = get_active_rule_values(group_code="level_mixing")

        self.assertEqual(len(values), 2)
        self.assertEqual([value.display_order for value in values], [1, 2])

        dsy_mix = values[0]
        bachelor_mix = values[1]

        self.assertEqual(dsy_mix.scope_value, "DSY + Advanced Diploma mixing")
        self.assertEqual(dsy_mix.from_level, "DSY")
        self.assertEqual(dsy_mix.to_level, "ADVANCED_DIPLOMA")
        self.assertEqual(dsy_mix.numeric_value, 1)
        self.assertEqual(str(dsy_mix.decimal_value), "2.50")
        self.assertTrue(dsy_mix.boolean_value)
        self.assertEqual(dsy_mix.json_value["intake_scope"], "both")
        self.assertEqual(dsy_mix.json_value["gpa_basis"], "level_cgpa")
        self.assertTrue(dsy_mix.json_value["undertaking_required"])
        self.assertFalse(dsy_mix.json_value["lower_level_course_withdrawal_allowed"])
        self.assertEqual(dsy_mix.json_value["lower_level_definition"], "from_level")
        self.assertEqual(dsy_mix.json_value["english_operator"], "IELTS_OR_FDL4")
        self.assertTrue(dsy_mix.needs_review)

        self.assertEqual(bachelor_mix.scope_value, "Advanced Diploma + Bachelor mixing")
        self.assertEqual(bachelor_mix.from_level, "ADVANCED_DIPLOMA")
        self.assertEqual(bachelor_mix.to_level, "BACHELOR")
        self.assertEqual(str(bachelor_mix.decimal_value), "2.75")
        self.assertTrue(bachelor_mix.json_value["undertaking_required"])
        self.assertFalse(bachelor_mix.json_value["lower_level_course_withdrawal_allowed"])

    def test_level_mixing_group_retires_old_placeholder_row(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        self.assertFalse(
            active_version.rule_values.filter(
                rule_definition__group__code="level_mixing",
                from_level="DIPLOMA",
                to_level="ADVANCED_DIPLOMA",
            ).exists()
        )
        self.assertFalse(
            active_version.rule_values.filter(
                rule_definition__group__code="level_mixing",
                scope_value__in=["Diploma -> Advanced Diploma", "Diploma to Advanced Diploma"],
            ).exists()
        )

    def test_get_active_rule_values_returns_seeded_probation_rows(self):
        values = get_active_rule_values(group_code="probation_undertaking")

        self.assertEqual(len(values), 2)
        by_scope = {(v.json_value or {}).get("probation_scope_code"): v for v in values}
        self.assertIn("probation_undertaking", by_scope)
        self.assertIn("at_risk_monitoring", by_scope)
        prob = by_scope["probation_undertaking"].json_value
        self.assertEqual(prob["scope_label"], "Probation undertaking")
        self.assertTrue(prob["applies_to_probation_students"])
        self.assertFalse(prob["applies_to_at_risk_students"])
        self.assertTrue(prob["undertaking_required"])
        self.assertEqual(prob["advisory_severity"], "high")
        atr = by_scope["at_risk_monitoring"].json_value
        self.assertEqual(atr["scope_label"], "At-risk monitoring")
        self.assertFalse(atr["applies_to_probation_students"])
        self.assertTrue(atr["applies_to_at_risk_students"])
        self.assertFalse(atr["undertaking_required"])
        self.assertEqual(atr["advisory_severity"], "medium")

    def test_get_active_rule_values_repeat_to_improve_has_withdrawal_field(self):
        values = get_active_rule_values(group_code="repeat_to_improve")
        self.assertEqual(len(values), 1)
        payload = values[0].json_value or {}
        self.assertTrue(payload.get("repeat_passed_course_allowed"))
        self.assertTrue(payload.get("undertaking_required"))
        self.assertFalse(payload.get("approval_required"))
        self.assertTrue(payload.get("repeated_passed_course_withdrawal_blocked"))

    def test_get_active_rule_values_returns_seeded_english_progression_rows(self):
        values = get_active_rule_values(group_code="english_progression")

        self.assertEqual(len(values), 3)
        self.assertEqual(values[0].from_level, "DIPLOMA")
        self.assertEqual(values[0].to_level, "ADVANCED_DIPLOMA")
        self.assertEqual(values[1].from_level, "ADVANCED_DIPLOMA")
        self.assertEqual(values[1].to_level, "BACHELOR")
        self.assertEqual(values[2].from_level, "BACHELOR")
        self.assertEqual(values[2].to_level, "")

    def test_get_active_rule_values_returns_seeded_withdrawal_rows(self):
        values = get_active_rule_values(group_code="withdrawal")

        self.assertEqual(len(values), 4)
        self.assertEqual([value.scope_value for value in values], ["Diploma", "Advanced Diploma", "Bachelor", "Bachelor-entry only"])
        self.assertEqual(values[0].json_value["maximum_withdrawals_allowed"], 2)
        self.assertEqual(values[0].json_value["limit_basis"], "current_level")
        self.assertEqual(values[0].json_value["withdrawal_deadline_week"], 8)
        self.assertTrue(values[0].json_value["applies_in_fall"])
        self.assertTrue(values[0].json_value["applies_in_spring"])
        self.assertFalse(values[0].json_value["applies_in_summer"])
        self.assertEqual(values[3].json_value["special_scope_code"], "bachelor_entry_only")
        self.assertEqual(values[3].json_value["limit_basis"], "cumulative_university_total")
        self.assertTrue(values[3].json_value["mixed_level_lower_course_withdrawal_blocked"])

    def test_get_active_rule_values_returns_seeded_postponement_row(self):
        values = get_active_rule_values(group_code="postponement")

        self.assertEqual(len(values), 1)
        row = values[0]
        self.assertEqual(row.scope_value, "General")
        self.assertEqual(row.json_value["maximum_standard_postponements"], 2)
        self.assertTrue(row.json_value["allows_consecutive_postponements"])
        self.assertTrue(row.json_value["allows_nonconsecutive_postponements"])
        self.assertEqual(row.json_value["limit_basis"], "university_period_total")
        self.assertEqual(row.json_value["postponement_deadline_week"], 10)
        self.assertTrue(row.json_value["applies_in_fall"])
        self.assertTrue(row.json_value["applies_in_spring"])
        self.assertFalse(row.json_value["applies_in_summer"])
        self.assertTrue(row.json_value["exceptional_third_postponement_allowed"])
        self.assertTrue(row.json_value["exceptional_circumstances_required"])
        self.assertEqual(row.json_value["exceptional_approval_body"], "branch_council")
        self.assertFalse(row.json_value["allowance_paid_during_postponement"])
        self.assertTrue(row.json_value["next_semester_status_update_required"])
        self.assertTrue(row.json_value["counts_toward_maximum_study_duration"])

    def test_get_active_rule_values_returns_seeded_prerequisite_coreg_row(self):
        values = get_active_rule_values(group_code="prerequisite_coreg")

        self.assertEqual(len(values), 1)
        row = values[0]
        self.assertEqual(row.scope_value, "General")
        self.assertTrue(row.json_value["same_semester_prerequisite_exception_allowed"])
        self.assertTrue(row.json_value["prerequisite_must_have_been_attempted_before"])
        self.assertTrue(row.json_value["prerequisite_must_be_failed_or_not_passed"])
        self.assertTrue(row.json_value["applies_to_all_courses"])
        self.assertFalse(row.json_value["applies_to_tagged_courses_only"])
        self.assertTrue(row.json_value["theory_practical_pairing_required"])
        self.assertEqual(row.json_value["pairing_enforcement_mode"], "soft_warning")
        self.assertTrue(row.json_value["special_approval_required"])
        self.assertEqual(row.json_value["approval_scope"], "both")
        self.assertTrue(row.json_value["block_invalid_prerequisite_selection"])
        self.assertTrue(row.json_value["warn_on_missing_theory_practical_pair"])
        self.assertTrue(row.json_value["allow_registrar_override"])

    def test_postponement_group_retires_old_general_placeholder_row(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        row = active_version.rule_values.get(rule_definition__group__code="postponement")

        self.assertNotIn("maximum_postponements_allowed", row.json_value)
        self.assertIn("maximum_standard_postponements", row.json_value)

    def test_prerequisite_coreg_group_retires_old_placeholder_shape(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        row = active_version.rule_values.get(rule_definition__group__code="prerequisite_coreg")

        self.assertNotIn("theory_practical_advised_together", row.json_value)
        self.assertIn("prerequisite_must_have_been_attempted_before", row.json_value)
        self.assertIn("pairing_enforcement_mode", row.json_value)

    def test_withdrawal_group_retires_old_general_placeholder_row(self):
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        self.assertFalse(
            active_version.rule_values.filter(
                rule_definition__group__code="withdrawal",
                scope_value="General",
            ).exists()
        )

    def test_curriculum_plan_lookup_by_specialization_and_version(self):
        course = Course.objects.create(code="EGCO3999", title="Advising Test Course", specialization="Computer Engineering", unit="EECE")
        plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2026",
            title="Computer Engineering 2026",
            active=True,
            created_by=self.manager,
            updated_by=self.manager,
        )
        CurriculumPlanCourse.objects.create(
            plan=plan,
            course=course,
            level_bucket="Level 3",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_1,
            recommended_semester="Semester 1",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )

        looked_up = get_curriculum_plan(specialization="Computer Engineering", curriculum_version="2026")

        self.assertEqual(looked_up, plan)
        self.assertEqual(looked_up.plan_courses.count(), 1)

    def test_rule_group_editor_updates_rule_and_creates_audit_log(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        rule_value = active_version.rule_values.filter(rule_definition__group__code="withdrawal").first()

        response = self.client.post(
            reverse("advising_policy_group", args=[active_version.pk, "withdrawal"]),
            {
                "action": "save",
                "value_id": rule_value.pk,
                f"row-{rule_value.pk}-level_or_scope": "Diploma",
                f"row-{rule_value.pk}-maximum_withdrawals_allowed": "2",
                f"row-{rule_value.pk}-limit_basis": "current_level",
                f"row-{rule_value.pk}-special_scope_code": "",
                f"row-{rule_value.pk}-withdrawal_deadline_week": "8",
                f"row-{rule_value.pk}-applies_in_fall": "true",
                f"row-{rule_value.pk}-applies_in_spring": "true",
                f"row-{rule_value.pk}-applies_in_summer": "false",
                f"row-{rule_value.pk}-mixed_level_lower_course_withdrawal_blocked": "true",
                f"row-{rule_value.pk}-restriction_note": "Mixed-level lower course cannot be withdrawn.",
                f"row-{rule_value.pk}-approval_mode": "ESCALATION_REQUIRED",
                f"row-{rule_value.pk}-approval_note": "Registrar escalation is required for special cases.",
                f"row-{rule_value.pk}-note": "Registrar confirmed this threshold.",
                f"row-{rule_value.pk}-active": "on",
                f"row-{rule_value.pk}-display_order": str(rule_value.display_order),
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        rule_value.refresh_from_db()
        self.assertEqual(rule_value.json_value["maximum_withdrawals_allowed"], 2)
        self.assertEqual(rule_value.json_value["withdrawal_deadline_week"], 8)
        self.assertTrue(rule_value.json_value["mixed_level_lower_course_withdrawal_blocked"])
        self.assertEqual(rule_value.json_value["approval_mode"], "ESCALATION_REQUIRED")
        self.assertTrue(
            RuleAuditLog.objects.filter(
                policy_version=active_version,
                rule_value=rule_value,
                action=RuleAuditLog.ACTION_UPDATED,
            ).exists()
        )

    def test_curriculum_page_saves_course_advising_meta(self):
        self.client.login(username="advising_admin", password="pass1234")
        course = Course.objects.create(code="EGCO3888", title="Signals for Advising", specialization="Computer Engineering", unit="EECE")
        plan = CurriculumPlan.objects.create(
            specialization="Computer Engineering",
            curriculum_version="2027",
            title="Computer Engineering 2027",
            active=True,
            created_by=self.manager,
            updated_by=self.manager,
        )
        plan_course = CurriculumPlanCourse.objects.create(
            plan=plan,
            course=course,
            level_bucket="Level 4",
            semester_in_level=CurriculumPlanCourse.SEMESTER_IN_LEVEL_2,
            recommended_semester="Semester 2",
            requirement_type=CurriculumPlanCourse.REQUIREMENT_SPECIALIZATION,
            display_order=1,
        )

        response = self.client.post(
            reverse("advising_curriculum_management") + f"?plan={plan.pk}",
            {
                "action": "save_meta",
                "plan_id": plan.pk,
                "plan_course_id": plan_course.pk,
                f"meta-{plan_course.pk}-offered_in_fall": "on",
                f"meta-{plan_course.pk}-offered_in_spring": "on",
                f"meta-{plan_course.pk}-theory_practical_pairing_group": "SIG-PRACT",
                f"meta-{plan_course.pk}-pairing_role": "PRACTICAL",
                f"meta-{plan_course.pk}-progression_category": "Core Foundations",
                f"meta-{plan_course.pk}-advisory_tags_text": "signal, prerequisite-heavy",
                f"meta-{plan_course.pk}-future_flags_text": '{"monitor": true}',
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        meta = CourseAdvisingMeta.objects.get(course=course)
        self.assertTrue(meta.offered_in_fall)
        self.assertTrue(meta.offered_in_spring)
        self.assertEqual(meta.pairing_role, "PRACTICAL")
        self.assertEqual(meta.progression_category, "Core Foundations")
        self.assertEqual(meta.advisory_tags, ["signal", "prerequisite-heavy"])

    def test_policy_overview_is_accessible_to_manager(self):
        self.client.login(username="advising_admin", password="pass1234")
        response = self.client.get(reverse("advising_policy_overview"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Advising Policy Overview")

    def test_policy_audit_history_handles_system_actor(self):
        RuleAuditLog.objects.create(
            action=RuleAuditLog.ACTION_CREATED,
            actor=None,
            entity_type="policy_seed",
            entity_id="seed",
            old_value={},
            new_value={"seeded": True},
            notes="Seeded by system.",
        )
        self.client.login(username="advising_admin", password="pass1234")

        response = self.client.get(reverse("advising_policy_audit"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "By System")
        self.assertContains(response, "Seeded by system.")

    def test_policy_group_editor_renders_seeded_english_progression_rows(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        response = self.client.get(reverse("advising_policy_group", args=[active_version.pk, "english_progression"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Diploma to Advanced Diploma")
        self.assertContains(response, "Advanced Diploma to Bachelor")
        self.assertContains(response, "Bachelor completion")
        self.assertContains(response, "Minimum earned credit hours")

    def test_policy_group_editor_saves_english_progression_decimal_fields(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        rule_value = active_version.rule_values.filter(
            rule_definition__group__code="english_progression",
            scope_value="Diploma to Advanced Diploma",
        ).get()

        response = self.client.post(
            reverse("advising_policy_group", args=[active_version.pk, "english_progression"]),
            {
                "action": "save",
                "value_id": rule_value.pk,
                f"row-{rule_value.pk}-scope_label": "Diploma to Advanced Diploma",
                f"row-{rule_value.pk}-current_level": "DIPLOMA",
                f"row-{rule_value.pk}-target_level": "ADVANCED_DIPLOMA",
                f"row-{rule_value.pk}-rule_kind": "progression",
                f"row-{rule_value.pk}-minimum_earned_credit_hours": "60",
                f"row-{rule_value.pk}-gpa_basis": "level_cgpa",
                f"row-{rule_value.pk}-minimum_gpa": "2.50",
                f"row-{rule_value.pk}-english_required": "true",
                f"row-{rule_value.pk}-english_requirement_type": "either",
                f"row-{rule_value.pk}-english_operator": "IELTS_OR_FDL4",
                f"row-{rule_value.pk}-minimum_ielts_score": "5.00",
                f"row-{rule_value.pk}-minimum_fdl4_score": "",
                f"row-{rule_value.pk}-eligibility_note": "Registrar confirmed threshold.",
                f"row-{rule_value.pk}-active": "on",
                f"row-{rule_value.pk}-needs_review": "",
                f"row-{rule_value.pk}-display_order": "1",
                f"row-{rule_value.pk}-note": "Saved from test.",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        rule_value.refresh_from_db()
        self.assertEqual(rule_value.json_value["minimum_gpa"], "2.50")
        self.assertEqual(rule_value.json_value["minimum_ielts_score"], "5.00")
        audit_log = rule_value.audit_logs.order_by("-created_at", "-id").first()
        self.assertIsNotNone(audit_log)
        self.assertEqual(audit_log.new_value["json_value"]["minimum_gpa"], "2.50")
        self.assertContains(response, "Rule kind")
        self.assertContains(response, "English operator")
        self.assertNotContains(response, "General progression")

    def test_policy_group_editor_renders_seeded_level_mixing_rows(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        response = self.client.get(reverse("advising_policy_group", args=[active_version.pk, "level_mixing"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DSY + Advanced Diploma mixing")
        self.assertContains(response, "Advanced Diploma + Bachelor mixing")
        self.assertContains(response, "Intake scope")
        self.assertContains(response, "Max mix count per student")
        self.assertContains(response, "Undertaking required")
        self.assertContains(response, "Lower-level course withdrawal allowed")
        self.assertNotContains(response, "Diploma to Advanced Diploma")

    def test_policy_group_editor_renders_seeded_withdrawal_rows(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        response = self.client.get(reverse("advising_policy_group", args=[active_version.pk, "withdrawal"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Diploma")
        self.assertContains(response, "Advanced Diploma")
        self.assertContains(response, "Bachelor-entry only")
        self.assertContains(response, "Limit basis")
        self.assertContains(response, "Withdrawal deadline week")
        self.assertContains(response, "Applies in Summer")
        self.assertContains(response, "Mixed-level lower course withdrawal blocked")

    def test_policy_group_editor_renders_seeded_probation_row(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        response = self.client.get(reverse("advising_policy_group", args=[active_version.pk, "probation_undertaking"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Probation undertaking")
        self.assertContains(response, "At-risk monitoring")
        self.assertContains(response, "Applies to probation students")
        self.assertContains(response, "Undertaking timing")
        self.assertContains(response, "Monitoring body")
        self.assertContains(response, "Advisory severity")

    def test_policy_group_editor_renders_repeat_to_improve_withdrawal_field(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        response = self.client.get(reverse("advising_policy_group", args=[active_version.pk, "repeat_to_improve"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Repeated passed course cannot be withdrawn")

    def test_policy_group_editor_renders_seeded_postponement_row(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        response = self.client.get(reverse("advising_policy_group", args=[active_version.pk, "postponement"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "General")
        self.assertContains(response, "Maximum standard postponements")
        self.assertContains(response, "Postponement deadline week")
        self.assertContains(response, "Exceptional third postponement allowed")
        self.assertContains(response, "Counts toward maximum study duration")

    def test_policy_group_editor_renders_seeded_prerequisite_coreg_row(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)

        response = self.client.get(reverse("advising_policy_group", args=[active_version.pk, "prerequisite_coreg"]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Prerequisite must have been attempted before")
        self.assertContains(response, "Prerequisite must be failed or not passed")
        self.assertContains(response, "Pairing enforcement mode")
        self.assertContains(response, "Approval route label")
        self.assertContains(response, "Allow registrar override")

    def test_policy_group_editor_handles_stale_probation_row_ids_without_404(self):
        self.client.login(username="advising_admin", password="pass1234")
        active_version = get_active_policy_version(DEFAULT_POLICY_PACK_CODE)
        definition = RuleDefinition.objects.get(group__code="probation_undertaking")
        original_count = active_version.rule_values.filter(rule_definition=definition).count()
        stale_value_id = 999999

        response = self.client.post(
            reverse("advising_policy_group", args=[active_version.pk, "probation_undertaking"]),
            {
                "action": "save",
                "value_id": stale_value_id,
                f"row-{stale_value_id}-scope_label": "Stale probation edit",
                f"row-{stale_value_id}-applies_to_probation_students": "true",
                f"row-{stale_value_id}-applies_to_at_risk_students": "true",
                f"row-{stale_value_id}-applies_to_all_students": "false",
                f"row-{stale_value_id}-probation_scope_code": "stale_probation_edit",
                f"row-{stale_value_id}-undertaking_required": "true",
                f"row-{stale_value_id}-undertaking_timing": "before_registration_finalization",
                f"row-{stale_value_id}-undertaking_note": "Saved from a stale editor state.",
                f"row-{stale_value_id}-special_follow_up_required": "true",
                f"row-{stale_value_id}-monitoring_required": "true",
                f"row-{stale_value_id}-monitoring_body": "student_progression_committee",
                f"row-{stale_value_id}-follow_up_note": "Committee follow-up remains required.",
                f"row-{stale_value_id}-advisory_severity": "high",
                f"row-{stale_value_id}-escalation_required": "false",
                f"row-{stale_value_id}-escalation_note": "No automatic escalation.",
                f"row-{stale_value_id}-note": "Created after stale row recovery.",
                f"row-{stale_value_id}-active": "on",
                f"row-{stale_value_id}-display_order": "2",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "saved as a new row")
        self.assertEqual(active_version.rule_values.filter(rule_definition=definition).count(), original_count + 1)
        self.assertTrue(
            active_version.rule_values.filter(
                rule_definition=definition,
                scope_value="Stale probation edit",
            ).exists()
        )
