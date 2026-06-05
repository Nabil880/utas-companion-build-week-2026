from __future__ import annotations

from django.db import transaction

from .evaluation_engine import RuleEvaluationEngine
from .evaluation_resolvers import AdvisingContextBuilder
from .evaluation_types import StudentEvaluationResult
from .models import StudentRuleEvaluationItem, StudentRuleEvaluationRun


def get_latest_evaluation_run(*, student, simulation_mode: bool = False):
    return (
        StudentRuleEvaluationRun.objects.select_related("policy_version", "curriculum_plan")
        .prefetch_related("items")
        .filter(student=student, simulation_mode=simulation_mode)
        .order_by("-evaluated_at", "-id")
        .first()
    )


@transaction.atomic
def persist_evaluation_result(*, context, evaluation: StudentEvaluationResult) -> StudentRuleEvaluationRun:
    run = StudentRuleEvaluationRun.objects.create(
        student=context.student,
        policy_version=context.policy_version,
        curriculum_plan=context.curriculum_plan,
        snapshot_fingerprint=AdvisingContextBuilder().build_fingerprint(context),
        target_courses_json=[course.code for course in context.target_courses],
        simulation_mode=context.simulation_mode,
        simulation_overrides_json=context.simulation_overrides,
        overall_status=evaluation.overall_status,
        top_issues=evaluation.top_issues,
        top_recommendations=evaluation.top_recommendations,
        result_count_by_status=evaluation.result_count_by_status,
    )
    StudentRuleEvaluationItem.objects.bulk_create(
        [
            StudentRuleEvaluationItem(
                run=run,
                order_index=index,
                rule_code=item.rule_code,
                rule_label=item.rule_label,
                category=item.category,
                status=item.status,
                allowed=item.allowed,
                severity=item.severity,
                short_reason=item.short_reason,
                detailed_reason=item.detailed_reason,
                data_used=item.data_used,
                source_rule_reference=item.source_rule_reference,
                recommendation=item.recommendation,
                needs_registrar_review=item.needs_registrar_review,
                target_course_code=item.target_course_code,
            )
            for index, item in enumerate(evaluation.results, start=1)
        ]
    )
    return run


def evaluate_student_profile(
    *,
    student,
    target_course_codes: list[str] | None = None,
    simulation_overrides: dict | None = None,
    persist: bool = True,
):
    engine = RuleEvaluationEngine()
    context, evaluation = engine.evaluate(
        student=student,
        target_course_codes=target_course_codes,
        simulation_overrides=simulation_overrides,
    )
    run = None
    if persist and not context.simulation_mode and context.policy_version:
        fingerprint = engine.context_builder.build_fingerprint(context)
        existing = (
            StudentRuleEvaluationRun.objects.filter(
                student=student,
                simulation_mode=False,
                snapshot_fingerprint=fingerprint,
                policy_version=context.policy_version,
            )
            .order_by("-evaluated_at", "-id")
            .first()
        )
        if existing:
            return existing, evaluation
        run = persist_evaluation_result(context=context, evaluation=evaluation)
    return run, evaluation


def is_evaluation_stale(*, student) -> bool:
    latest = get_latest_evaluation_run(student=student, simulation_mode=False)
    if latest is None:
        return True
    builder = AdvisingContextBuilder()
    context = builder.build(student=student)
    if not context.policy_version:
        return True
    return builder.build_fingerprint(context) != latest.snapshot_fingerprint


def rerun_student_profile_evaluation(*, student):
    engine = RuleEvaluationEngine()
    context, evaluation = engine.evaluate(student=student)
    if not context.policy_version:
        return None, evaluation
    run = persist_evaluation_result(context=context, evaluation=evaluation)
    return run, evaluation
