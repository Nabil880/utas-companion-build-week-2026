from __future__ import annotations

from collections import Counter
from decimal import Decimal

from django.utils import timezone

from apps.catalog.term_sequence import count_regular_semesters_between, normalize_term_label, resolve_term_row

from .evaluation_resolvers import AdvisingContextBuilder, AdvisingEvaluationContext, PolicyResolver, _next_level, _normalize_level
from .evaluation_types import RuleEvaluationResult, StudentEvaluationResult
from .models import CourseAdvisingMeta


def _decimal(value) -> Decimal | None:
    if value in ("", None):
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _bool_or_none(value):
    if value in ("", None):
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes"}:
        return True
    if text in {"false", "0", "no"}:
        return False
    return None


def _select_probation_undertaking_rule(rules, *, on_probation: bool, at_risk: bool):
    """
    Pick the active policy row for the student's probation vs at-risk-only state.
    Probation rows take precedence when the student is on probation; at-risk-only rows
    must not force undertaking requirements onto at-risk students who are not on probation.
    """
    if not rules:
        return None
    ordered = sorted(rules, key=lambda r: (r.display_order, r.pk))
    if on_probation:
        for r in ordered:
            p = r.json_value or {}
            if _bool_or_none(p.get("applies_to_probation_students")) is True:
                return r
        return None
    if at_risk:
        for r in ordered:
            p = r.json_value or {}
            if _bool_or_none(p.get("applies_to_at_risk_students")) is not True:
                continue
            if _bool_or_none(p.get("applies_to_probation_students")) is True:
                continue
            return r
        for r in ordered:
            p = r.json_value or {}
            if _bool_or_none(p.get("applies_to_at_risk_students")) is True:
                return r
        return None
    return None


def _int_or_none(value):
    if value in ("", None):
        return None
    try:
        return int(value)
    except Exception:
        return None


def _status_severity(status: str) -> str:
    return {
        "PASS": "low",
        "INFO": "low",
        "WARN": "medium",
        "UNKNOWN": "medium",
        "BLOCK": "high",
    }.get(status, "medium")


def _passed_credit_hours(context: AdvisingEvaluationContext) -> Decimal | None:
    if not context.course_attempts:
        return None
    return sum(
        (attempt.credit_hours or Decimal("0"))
        for attempt in context.latest_attempt_by_course.values()
        if attempt.passed
    )


def _progression_rule_payload(rule):
    return rule.json_value or {}


def _english_signal_from_imported_status(eligibility_status: str) -> str | None:
    text = str(eligibility_status or "").strip().lower()
    if not text or "english" not in text:
        return None
    if any(token in text for token in ["met", "satisfied", "cleared", "eligible", "pass"]):
        return "SATISFIED"
    if any(token in text for token in ["missing", "not met", "blocked", "pending", "required"]):
        return "MISSING"
    return None


def _evaluate_english_gate(*, context: AdvisingEvaluationContext, rule) -> dict:
    payload = _progression_rule_payload(rule)
    english_required = _bool_or_none(payload.get("english_required"))
    requirement_type = (payload.get("english_requirement_type") or "").lower()
    english_operator = (payload.get("english_operator") or "").upper()
    ielts = _decimal(context.snapshot_data.get("ielts_score"))
    fdl4 = _decimal(context.snapshot_data.get("fdl4_score"))
    min_ielts = _decimal(payload.get("minimum_ielts_score"))
    min_fdl4 = _decimal(payload.get("minimum_fdl4_score"))
    imported_signal = _english_signal_from_imported_status(context.snapshot_data.get("eligibility_status") or "")

    data_used = {
        "english_required": english_required,
        "english_requirement_type": requirement_type or "none",
        "english_operator": english_operator or "NONE",
        "ielts_score": str(ielts) if ielts is not None else None,
        "fdl4_score": str(fdl4) if fdl4 is not None else None,
        "minimum_ielts_score": str(min_ielts) if min_ielts is not None else None,
        "minimum_fdl4_score": str(min_fdl4) if min_fdl4 is not None else None,
        "eligibility_status": context.snapshot_data.get("eligibility_status") or "",
        "imported_english_signal": imported_signal,
    }

    if english_required is False or requirement_type in {"", "none"} or english_operator == "NONE":
        return {
            "check_status": "NOT_APPLICABLE",
            "compact_display": "Satisfied",
            "status": "PASS",
            "allowed": True,
            "short_reason": "English requirement is not required for this rule.",
            "detailed_reason": "The active policy row does not require English evidence for this decision.",
            "recommendation": "No English evidence is needed for this rule row.",
            "needs_registrar_review": rule.needs_review,
            "data_used": data_used,
        }

    ielts_met = False
    fdl4_met = False
    threshold_configured = False

    if requirement_type == "ielts" or english_operator == "IELTS_ONLY":
        threshold_configured = min_ielts is not None
        if ielts is not None and min_ielts is not None:
            ielts_met = ielts >= min_ielts
    elif requirement_type == "fdl4" or english_operator == "FDL4_ONLY":
        threshold_configured = min_fdl4 is not None
        if fdl4 is not None and min_fdl4 is not None:
            fdl4_met = fdl4 >= min_fdl4
    else:
        threshold_configured = min_ielts is not None or min_fdl4 is not None
        if ielts is not None and min_ielts is not None:
            ielts_met = ielts >= min_ielts
        if fdl4 is not None and min_fdl4 is not None:
            fdl4_met = fdl4 >= min_fdl4

    if threshold_configured:
        met = ielts_met or fdl4_met
        evidence_missing = (
            (english_operator == "IELTS_ONLY" and ielts is None)
            or (english_operator == "FDL4_ONLY" and fdl4 is None)
            or (english_operator in {"", "IELTS_OR_FDL4"} and ielts is None and fdl4 is None)
        )
        if met:
            return {
                "check_status": "MET",
                "compact_display": "Satisfied",
                "status": "PASS",
                "allowed": True,
                "short_reason": "English requirement is satisfied.",
                "detailed_reason": "The available English evidence meets the configured policy threshold.",
                "recommendation": "English requirement is met for this evaluation (advisory context; projections are not gated solely on English).",
                "needs_registrar_review": rule.needs_review,
                "data_used": data_used,
            }
        if evidence_missing:
            return {
                "check_status": "MISSING_DATA",
                "compact_display": "Pending",
                "status": "UNKNOWN",
                "allowed": None,
                "short_reason": "English requirement cannot be fully determined.",
                "detailed_reason": "The policy has an English threshold, but the required IELTS or FDL4 evidence is missing from the current student data.",
                "recommendation": "Provide the missing English evidence to complete the progression check.",
                "needs_registrar_review": rule.needs_review,
                "data_used": data_used,
            }
        return {
            "check_status": "NOT_MET",
            "compact_display": "Attention needed",
            "status": "BLOCK",
            "allowed": False,
            "short_reason": "English requirement not yet satisfied.",
            "detailed_reason": "The available English score does not meet the configured policy threshold.",
            "recommendation": "Advisor review recommended; confirm English evidence with the student (projections may still draft for discussion).",
            "needs_registrar_review": rule.needs_review,
            "data_used": data_used,
        }

    if imported_signal == "SATISFIED":
        return {
            "check_status": "MET",
            "compact_display": "Satisfied",
            "status": "PASS",
            "allowed": True,
            "short_reason": "English evidence appears satisfied from imported advising data.",
            "detailed_reason": "The active rule requires English evidence, and the imported advising status explicitly indicates the English requirement is satisfied even though numeric thresholds are not configured yet.",
            "recommendation": "Registrar should still confirm the missing numeric threshold in policy.",
            "needs_registrar_review": True,
            "data_used": data_used,
        }
    if imported_signal == "MISSING":
        return {
            "check_status": "MISSING_DATA",
            "compact_display": "Missing",
            "status": "UNKNOWN",
            "allowed": None,
            "short_reason": "English evidence is still unresolved.",
            "detailed_reason": "The active rule requires English evidence, but the policy thresholds are not configured and the imported advising status indicates English evidence is still unresolved.",
            "recommendation": "Collect English evidence and confirm the numeric threshold in policy.",
            "needs_registrar_review": True,
            "data_used": data_used,
        }
    return {
        "check_status": "MISSING_DATA",
        "compact_display": "Pending",
        "status": "UNKNOWN",
        "allowed": None,
        "short_reason": "English requirement is pending policy-confirmed evidence.",
        "detailed_reason": "The active rule requires English evidence, but the policy thresholds are still blank and the current student data does not provide a reliable system-confirmed English satisfaction signal.",
        "recommendation": "Keep progression pending until English evidence and policy thresholds are confirmed.",
        "needs_registrar_review": True,
        "data_used": data_used,
    }


def _make_result(
    *,
    context: AdvisingEvaluationContext,
    rule_code: str,
    rule_label: str,
    category: str,
    status: str,
    allowed: bool | None,
    short_reason: str,
    detailed_reason: str,
    data_used: dict,
    source_rule_reference: str,
    recommendation: str,
    needs_registrar_review: bool = False,
    severity: str | None = None,
    target_course_code: str = "",
) -> RuleEvaluationResult:
    return RuleEvaluationResult(
        rule_code=rule_code,
        rule_label=rule_label,
        category=category,
        status=status,
        allowed=allowed,
        severity=severity or _status_severity(status),
        short_reason=short_reason,
        detailed_reason=detailed_reason,
        data_used=data_used,
        policy_version_id=context.policy_version.pk if context.policy_version else None,
        source_rule_reference=source_rule_reference,
        recommendation=recommendation,
        needs_registrar_review=needs_registrar_review,
        evaluated_at=timezone.now(),
        target_course_code=target_course_code,
    )


class BaseEvaluator:
    rule_code = ""
    rule_label = ""
    category = ""

    def evaluate(self, context: AdvisingEvaluationContext, previous_results: list[RuleEvaluationResult]) -> list[RuleEvaluationResult]:
        raise NotImplementedError


class EnglishRequirementEvaluator(BaseEvaluator):
    rule_code = "english_requirement"
    rule_label = "English requirement (advisory)"
    category = "english"

    def evaluate(self, context, previous_results):
        rule = PolicyResolver().progression_rule(current_level=context.current_level_key)
        if not context.policy_version or not rule:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="No active English requirement rule is configured.",
                    detailed_reason="The active published policy does not currently expose a level-aware English & Progression row for this student.",
                    data_used={"current_level": context.current_level_key},
                    source_rule_reference="english_progression",
                    recommendation="Registrar should confirm the English progression requirements in the active policy pack.",
                    needs_registrar_review=True,
                )
            ]
        english = _evaluate_english_gate(context=context, rule=rule)
        payload = _progression_rule_payload(rule)
        data_used = {
            **english["data_used"],
            "student_id": context.student.student_id,
            "rule_scope_label": payload.get("scope_label") or rule.scope_value,
            "current_level": payload.get("current_level") or context.current_level_key,
            "target_level": payload.get("target_level") or "",
            "rule_kind": payload.get("rule_kind") or "progression",
            "english_check_status": english["check_status"],
            "english_display": english["compact_display"],
        }
        source = f"{rule.rule_definition.code}:{rule.pk}"
        return [
            _make_result(
                context=context,
                rule_code=self.rule_code,
                rule_label=self.rule_label,
                category=self.category,
                status=english["status"],
                allowed=english["allowed"],
                short_reason=english["short_reason"],
                detailed_reason=english["detailed_reason"],
                data_used=data_used,
                source_rule_reference=source,
                recommendation=english["recommendation"],
                needs_registrar_review=english["needs_registrar_review"],
            )
        ]


class ProgressionEvaluator(BaseEvaluator):
    rule_code = "progression_eligibility"
    rule_label = "Eligible for next level?"
    category = "progression"

    def evaluate(self, context, previous_results):
        rule = PolicyResolver().progression_rule(current_level=context.current_level_key)
        english_result = next((item for item in previous_results if item.rule_code == "english_requirement"), None)
        if not context.policy_version or not rule:
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="No progression rule is configured.", detailed_reason="The active policy pack does not expose a level-aware English & Progression row for this student.", data_used={"current_level": context.current_level_key, "progression_status": "NO_RULE", "progression_display": "No rule"}, source_rule_reference="english_progression", recommendation="Registrar should complete the progression rule configuration.", needs_registrar_review=True)]

        payload = _progression_rule_payload(rule)
        rule_kind = payload.get("rule_kind") or "progression"
        min_credits = payload.get("minimum_earned_credit_hours")
        gpa_basis = payload.get("gpa_basis") or ""
        minimum_gpa = _decimal(payload.get("minimum_gpa"))
        earned_credits = _passed_credit_hours(context)
        level_gpa = _decimal(context.snapshot_data.get("level_gpa"))
        cumulative_gpa = _decimal(context.snapshot_data.get("cumulative_gpa"))
        target_level = payload.get("target_level") or ""

        credit_check_status = "NOT_APPLICABLE"
        gpa_check_status = "NOT_APPLICABLE"
        english_check_status = "NOT_APPLICABLE"
        missing_requirements = []
        blockers = []

        if min_credits in ("", None):
            credit_check_status = "MISSING_DATA"
            missing_requirements.append("Configured minimum earned credit hours")
        elif earned_credits is None:
            credit_check_status = "MISSING_DATA"
            missing_requirements.append("Earned credit hours from transcript history")
        elif earned_credits >= Decimal(str(min_credits)):
            credit_check_status = "MET"
        else:
            credit_check_status = "NOT_MET"
            blockers.append(f"Earned credit hours {earned_credits} are below the required {min_credits}.")

        gpa_value = None
        gpa_label = "GPA"
        if gpa_basis == "level_cgpa":
            gpa_value = level_gpa
            gpa_label = "Level GPA"
        elif gpa_basis == "overall_cgpa":
            gpa_value = cumulative_gpa
            gpa_label = "Overall CGPA"

        if gpa_basis in {"", None}:
            gpa_check_status = "MISSING_DATA"
            missing_requirements.append("Configured GPA basis")
        elif minimum_gpa is None:
            gpa_check_status = "MISSING_DATA"
            missing_requirements.append("Configured minimum GPA")
        elif gpa_value is None:
            gpa_check_status = "MISSING_DATA"
            missing_requirements.append(gpa_label)
        elif gpa_value >= minimum_gpa:
            gpa_check_status = "MET"
        else:
            gpa_check_status = "NOT_MET"
            blockers.append(f"{gpa_label} {gpa_value} is below the required {minimum_gpa}.")

        if english_result:
            english_check_status = english_result.data_used.get("english_check_status") or (
                "MET" if english_result.status == "PASS" else "NOT_MET" if english_result.status == "BLOCK" else "MISSING_DATA"
            )
            if english_check_status == "NOT_MET":
                blockers.append("English requirement not yet satisfied (advisory review recommended).")
            elif english_check_status == "MISSING_DATA":
                missing_requirements.append("Confirmed English evidence")
        else:
            english_check_status = "MISSING_DATA"
            missing_requirements.append("English evaluation")

        progression_status = "PENDING"
        summary_text = "Progression remains pending."
        recommendation = "Review the missing progression inputs and open items."

        if blockers:
            progression_status = "COMPLETION_NOT_READY" if rule_kind == "completion" else "NOT_ELIGIBLE"
            summary_text = "Completion requirements are not met." if rule_kind == "completion" else "Progression requirements are not met."
            recommendation = "Resolve credit/GPA shortfalls as applicable; confirm English evidence as an advisory matter before final progression decisions."
        elif missing_requirements:
            progression_status = "PENDING"
            summary_text = "Progression is pending more information." if rule_kind != "completion" else "Completion status is pending more information."
            recommendation = "Provide the missing inputs or complete the policy row before finalizing progression."
        else:
            progression_status = "COMPLETION_READY" if rule_kind == "completion" else "ELIGIBLE"
            summary_text = "Completion requirements are met." if rule_kind == "completion" else "Progression requirements are met."
            recommendation = "The student satisfies the active policy rule."

        status = "PASS" if progression_status in {"ELIGIBLE", "COMPLETION_READY"} else "BLOCK" if progression_status in {"NOT_ELIGIBLE", "COMPLETION_NOT_READY"} else "UNKNOWN"
        allowed = True if status == "PASS" else False if status == "BLOCK" else None
        compact_display = {
            "ELIGIBLE": "Eligible",
            "NOT_ELIGIBLE": "Not eligible",
            "PENDING": "Pending",
            "NO_RULE": "No rule",
            "COMPLETION_READY": "Completion ready",
            "COMPLETION_NOT_READY": "Completion not ready",
        }.get(progression_status, "Pending")
        reasoning_parts = []
        if blockers:
            reasoning_parts.append(" ".join(blockers))
        if missing_requirements:
            reasoning_parts.append(f"Missing or unresolved inputs: {', '.join(sorted(set(missing_requirements)))}.")
        if not reasoning_parts and status == "PASS":
            reasoning_parts.append("Credits, GPA, and English evidence checks are all satisfied under the active policy row.")
        reasoning_text = " ".join(reasoning_parts)

        data_used = {
            "student_id": context.student.student_id,
            "policy_version_id": context.policy_version.pk if context.policy_version else None,
            "rule_scope_label": payload.get("scope_label") or rule.scope_value,
            "current_level": payload.get("current_level") or context.current_level_key,
            "target_level": target_level,
            "rule_kind": rule_kind,
            "minimum_earned_credit_hours": min_credits,
            "earned_credit_hours": str(earned_credits) if earned_credits is not None else None,
            "credit_check_status": credit_check_status,
            "gpa_basis": gpa_basis,
            "minimum_gpa": str(minimum_gpa) if minimum_gpa is not None else None,
            "gpa_value_used": str(gpa_value) if gpa_value is not None else None,
            "gpa_value_label": gpa_label,
            "gpa_check_status": gpa_check_status,
            "english_check_status": english_check_status,
            "missing_requirements": missing_requirements,
            "progression_status": progression_status,
            "progression_display": compact_display,
            "summary_text": summary_text,
            "reasoning_text": reasoning_text,
            "source_snapshot": {
                "student_id": context.student.student_id,
                "academic_level": context.snapshot_data.get("academic_level"),
                "specialization": context.snapshot_data.get("specialization"),
                "level_gpa": str(level_gpa) if level_gpa is not None else None,
                "cumulative_gpa": str(cumulative_gpa) if cumulative_gpa is not None else None,
                "ielts_score": str(_decimal(context.snapshot_data.get("ielts_score"))) if _decimal(context.snapshot_data.get("ielts_score")) is not None else None,
                "fdl4_score": str(_decimal(context.snapshot_data.get("fdl4_score"))) if _decimal(context.snapshot_data.get("fdl4_score")) is not None else None,
                "eligibility_status": context.snapshot_data.get("eligibility_status") or "",
            },
        }
        source = f"{rule.rule_definition.code}:{rule.pk}"

        short_reason = summary_text[:-1] if summary_text.endswith(".") else summary_text
        return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status=status, allowed=allowed, short_reason=short_reason, detailed_reason=reasoning_text or summary_text, data_used=data_used, source_rule_reference=source, recommendation=recommendation, needs_registrar_review=rule.needs_review or english_check_status == "MISSING_DATA")]


class LevelMixingEvaluator(BaseEvaluator):
    rule_code = "level_mixing"
    rule_label = "Can mix levels?"
    category = "mixing"

    def evaluate(self, context, previous_results):
        next_level = context.next_level_key or _next_level(context.current_level_key)
        if not next_level:
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="INFO", allowed=None, short_reason="No higher level transition applies.", detailed_reason="The current academic level does not map to a higher level transition in the engine.", data_used={"current_level": context.current_level_key, "target_level": "", "level_mixing_status": "NO_RULE", "level_mixing_display": "No rule", "gpa_check_status": "NOT_APPLICABLE", "english_check_status": "NOT_APPLICABLE"}, source_rule_reference="level_mixing", recommendation="No level mixing decision is needed for this student right now.")]

        rule = PolicyResolver().level_mixing_rule(from_level=context.current_level_key, to_level=next_level)
        if not rule:
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="INFO", allowed=None, short_reason="No level mixing rule is configured.", detailed_reason=f"The active policy does not define mixing from {context.current_level_key} to {next_level}.", data_used={"current_level": context.current_level_key, "target_level": next_level, "level_mixing_status": "NO_RULE", "level_mixing_display": "No rule", "gpa_check_status": "NOT_APPLICABLE", "english_check_status": "NOT_APPLICABLE"}, source_rule_reference="level_mixing", recommendation="Registrar should confirm the level mixing transition rule.", needs_registrar_review=True)]

        payload = rule.json_value or {}
        allowed_flag = _bool_or_none(payload.get("allowed"))
        min_gpa = _decimal(payload.get("minimum_gpa"))
        gpa_basis = payload.get("gpa_basis") or "overall_cgpa"
        intake_scope = payload.get("intake_scope") or "both"
        cumulative_gpa = _decimal(context.snapshot_data.get("cumulative_gpa"))
        level_gpa = _decimal(context.snapshot_data.get("level_gpa"))
        gpa_value = level_gpa if gpa_basis == "level_cgpa" else cumulative_gpa
        english = _evaluate_english_gate(context=context, rule=rule)
        blockers = []
        missing = []
        gpa_check_status = "NOT_APPLICABLE"
        english_check_status = english["check_status"]

        student_intake = (getattr(context.student, "intake_regime", "") or "").lower()
        if intake_scope not in {"", "both"} and student_intake and student_intake != intake_scope:
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="INFO", allowed=None, short_reason="No level mixing rule matches the student's intake.", detailed_reason=f"The active row applies to {intake_scope} intake students, but this student is classified as {student_intake}.", data_used={"current_level": context.current_level_key, "target_level": next_level, "intake_scope": intake_scope, "student_intake": student_intake, "level_mixing_status": "NO_RULE", "level_mixing_display": "No rule", "gpa_check_status": "NOT_APPLICABLE", "english_check_status": english_check_status}, source_rule_reference=f"{rule.rule_definition.code}:{rule.pk}", recommendation="Use a rule row that matches the student's intake classification if one is required.", needs_registrar_review=rule.needs_review)]

        if allowed_flag is None:
            missing.append("allowed flag")
        elif allowed_flag is False:
            blockers.append("The active policy does not allow this level mixing transition.")
        if min_gpa is not None:
            if gpa_value is None:
                gpa_check_status = "MISSING_DATA"
                missing.append("level GPA" if gpa_basis == "level_cgpa" else "cumulative GPA")
            elif gpa_value >= min_gpa:
                gpa_check_status = "MET"
            elif gpa_value < min_gpa:
                gpa_check_status = "NOT_MET"
                blockers.append(f"{'Level GPA' if gpa_basis == 'level_cgpa' else 'Cumulative GPA'} {gpa_value} is below the required {min_gpa}.")
        else:
            gpa_check_status = "NOT_APPLICABLE"
        if english_check_status == "NOT_MET":
            blockers.append("English requirement not yet satisfied for level mixing (advisory review).")
        elif english_check_status == "MISSING_DATA":
            missing.append("English evidence")

        if blockers:
            level_mixing_status = "NOT_ALLOWED"
            compact_display = "Not allowed"
            status = "BLOCK"
            allowed = False
            short_reason = "Level mixing is not allowed."
            detailed_reason = " ".join(blockers)
            recommendation = "Keep advising within the current level until credit/GPA policy issues are resolved; treat English gaps as advisory for projections."
        elif missing:
            level_mixing_status = "PENDING"
            compact_display = "Pending"
            status = "UNKNOWN"
            allowed = None
            short_reason = "Level mixing is pending more information."
            detailed_reason = f"The engine is missing or cannot confirm: {', '.join(sorted(set(missing)))}."
            recommendation = "Provide the missing inputs or complete the policy row before allowing level mixing."
        else:
            level_mixing_status = "ALLOWED"
            compact_display = "Allowed"
            status = "PASS"
            allowed = True
            short_reason = "Level mixing is allowed."
            detailed_reason = f"The student satisfies the active transition rule from {context.current_level_key} to {next_level}."
            recommendation = "Mixing into the next level is allowed under the active policy."

        data_used = {
            "current_level": context.current_level_key,
            "target_level": next_level,
            "rule_scope_label": payload.get("scope_label") or rule.scope_value,
            "intake_scope": intake_scope,
            "student_intake": student_intake or None,
            "allowed": allowed_flag,
            "minimum_gpa": str(min_gpa) if min_gpa is not None else None,
            "gpa_basis": gpa_basis,
            "gpa_value_used": str(gpa_value) if gpa_value is not None else None,
            "cumulative_gpa": str(cumulative_gpa) if cumulative_gpa is not None else None,
            "level_gpa": str(level_gpa) if level_gpa is not None else None,
            "gpa_check_status": gpa_check_status,
            "english_check_status": english_check_status,
            "english_display": english["compact_display"],
            "level_mixing_status": level_mixing_status,
            "level_mixing_display": compact_display,
            "reasoning_text": detailed_reason,
            "source_snapshot": {
                "student_id": context.student.student_id,
                "academic_level": context.snapshot_data.get("academic_level"),
                "intake_regime": getattr(context.student, "intake_regime", ""),
                "level_gpa": str(level_gpa) if level_gpa is not None else None,
                "cumulative_gpa": str(cumulative_gpa) if cumulative_gpa is not None else None,
                "ielts_score": english["data_used"].get("ielts_score"),
                "fdl4_score": english["data_used"].get("fdl4_score"),
            },
        }
        source = f"{rule.rule_definition.code}:{rule.pk}"
        return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status=status, allowed=allowed, short_reason=short_reason, detailed_reason=detailed_reason, data_used=data_used, source_rule_reference=source, recommendation=recommendation, needs_registrar_review=rule.needs_review or english_check_status == "MISSING_DATA")]


class StudyDurationEvaluator(BaseEvaluator):
    rule_code = "study_duration"
    rule_label = "Study duration status?"
    category = "duration"

    def evaluate(self, context, previous_results):
        rule = next((value for value in PolicyResolver().group_values("study_duration") if _normalize_level(value.json_value.get("level") or value.scope_value) == context.current_level_key), None)
        if not rule:
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="INFO", allowed=None, short_reason="No study duration rule is configured.", detailed_reason=f"The active policy does not define duration thresholds for {context.current_level_key}.", data_used={"current_level": context.current_level_key, "study_duration_status": "NO_RULE", "study_duration_display": "No rule"}, source_rule_reference="study_duration", recommendation="Registrar should configure the study duration row for this academic level.", needs_registrar_review=True)]

        intake = (context.student.dept_entry_term_label or context.snapshot_data.get("intake_semester") or "").strip()
        current = (context.snapshot_data.get("current_semester_label") or "").strip()
        max_years = rule.json_value.get("maximum_study_years")
        warning_threshold = rule.json_value.get("warning_threshold")
        escalation_threshold = rule.json_value.get("escalation_threshold")
        start_term_label = normalize_term_label(intake)
        current_term_label = normalize_term_label(current)
        start_term = resolve_term_row(intake)
        current_term = resolve_term_row(current)
        maximum_regular_semesters = int(max_years) * 2 if max_years not in ("", None) else None
        data_used = {
            "current_level": context.current_level_key,
            "start_term": start_term_label or None,
            "current_term": current_term_label or None,
            "maximum_study_years": max_years,
            "maximum_regular_semesters": maximum_regular_semesters,
            "warning_threshold": warning_threshold,
            "escalation_threshold": escalation_threshold,
        }
        source = f"{rule.rule_definition.code}:{rule.pk}"
        if not intake or not current:
            data_used.update(
                {
                    "study_duration_status": "PENDING",
                    "study_duration_display": "Pending",
                    "regular_semesters_used": None,
                    "regular_semesters_remaining": None,
                    "study_duration_reasoning": "The department start term or current term is missing, so regular-semester duration cannot be calculated.",
                }
            )
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Study duration cannot be calculated.", detailed_reason="The department start term or current term is missing, so regular-semester duration cannot be determined.", data_used=data_used, source_rule_reference=source, recommendation="Provide both the department start term and current term to complete the duration check.", needs_registrar_review=rule.needs_review)]

        if not start_term or not current_term:
            data_used.update(
                {
                    "study_duration_status": "PENDING",
                    "study_duration_display": "Pending",
                    "regular_semesters_used": None,
                    "regular_semesters_remaining": None,
                    "study_duration_reasoning": "One or more term labels could not be resolved through AcademicTermSequence.",
                }
            )
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Study duration term resolution is incomplete.", detailed_reason="The start term or current term could not be mapped through the AcademicTermSequence table.", data_used=data_used, source_rule_reference=source, recommendation="Ensure the imported start and current terms can be normalized into AcademicTermSequence labels.", needs_registrar_review=True)]

        regular_semesters_used = count_regular_semesters_between(
            start_semester_number=start_term.semester_number,
            end_semester_number=current_term.semester_number,
        )
        regular_semesters_remaining = (
            maximum_regular_semesters - regular_semesters_used
            if maximum_regular_semesters is not None
            else None
        )
        data_used.update(
            {
                "start_term_semester_number": start_term.semester_number,
                "current_term_semester_number": current_term.semester_number,
                "regular_semesters_used": regular_semesters_used,
                "regular_semesters_remaining": regular_semesters_remaining,
            }
        )

        if maximum_regular_semesters is None:
            study_duration_status = "PENDING"
            display = "Pending"
            status = "UNKNOWN"
            allowed = None
            reasoning = "The active policy row does not define maximum study years, so maximum regular semesters could not be derived."
            recommendation = "Complete the study-duration policy row with a maximum study-year value."
        elif regular_semesters_used > maximum_regular_semesters:
            study_duration_status = "EXCEEDED"
            display = "Exceeded"
            status = "BLOCK"
            allowed = False
            reasoning = f"The student has used {regular_semesters_used} regular semesters, above the allowed maximum of {maximum_regular_semesters}. Summer terms are not counted in this budget."
            recommendation = "Escalate the case because the allowed regular-semester duration has been exceeded."
        elif escalation_threshold not in ("", None) and regular_semesters_used >= int(escalation_threshold):
            study_duration_status = "CRITICAL"
            display = "Critical"
            status = "BLOCK"
            allowed = False
            reasoning = f"The student has used {regular_semesters_used} regular semesters, meeting or exceeding the escalation threshold of {escalation_threshold}. The calculation counts only Fall and Spring."
            recommendation = "Escalate the case for registrar review based on the duration threshold."
        elif warning_threshold not in ("", None) and regular_semesters_used >= int(warning_threshold):
            study_duration_status = "WARNING"
            display = "Warning"
            status = "WARN"
            allowed = True
            reasoning = f"The student has used {regular_semesters_used} regular semesters, meeting the warning threshold of {warning_threshold}. The calculation counts only Fall and Spring."
            recommendation = "Discuss study-duration risk and monitor the remaining regular semesters closely."
        else:
            study_duration_status = "NORMAL"
            display = "Normal"
            status = "PASS"
            allowed = True
            reasoning = f"The student has used {regular_semesters_used} regular semesters and remains within the allowed maximum of {maximum_regular_semesters}. Summer terms are excluded from the default regular-semester budget."
            recommendation = "No study-duration action is required."

        data_used.update(
            {
                "study_duration_status": study_duration_status,
                "study_duration_display": display,
                "study_duration_reasoning": reasoning,
            }
        )
        return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status=status, allowed=allowed, short_reason=f"Study duration is {display.lower()}.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation=recommendation, needs_registrar_review=rule.needs_review or study_duration_status in {"CRITICAL", "EXCEEDED"}, severity="critical" if study_duration_status in {"CRITICAL", "EXCEEDED"} else None)]


class UndertakingEvaluator(BaseEvaluator):
    rule_code = "probation_undertaking"
    rule_label = "Probation / undertaking status?"
    category = "undertaking"

    def evaluate(self, context, previous_results):
        resolver = PolicyResolver()
        rules = resolver.group_values("probation_undertaking")
        probation_text = str(
            context.snapshot_data.get("probation_status")
            or context.snapshot_data.get("probation_label")
            or ""
        ).strip()
        on_probation = bool(context.snapshot_data.get("is_on_probation")) or (
            "probation" in probation_text.lower()
            and all(token not in probation_text.lower() for token in ["no", "none", "not on", "clear"])
        )
        cgpa = _decimal(context.snapshot_data.get("cumulative_gpa"))
        sem_gpa = _decimal(context.snapshot_data.get("semester_gpa"))
        at_risk = (
            not on_probation
            and (
                (cgpa is not None and cgpa < Decimal("2.0"))
                or (sem_gpa is not None and sem_gpa < Decimal("2.0"))
            )
        )

        if not rules:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="INFO",
                    allowed=None,
                    short_reason="No probation policy is configured.",
                    detailed_reason="The active policy does not currently define probation undertaking or monitoring behavior.",
                    data_used={
                        "probation_evaluation_status": "NO_RULE",
                        "probation_display": "No rule",
                        "student_probation_status": "Probation" if on_probation else "At risk" if at_risk else "Unknown",
                        "undertaking_required": None,
                        "undertaking_timing": "",
                        "special_follow_up_required": None,
                        "monitoring_required": None,
                        "monitoring_body": "",
                        "advisory_severity": "",
                        "escalation_required": None,
                        "reasoning_text": "The active policy does not currently define probation undertaking or monitoring behavior.",
                    },
                    source_rule_reference="probation_undertaking",
                    recommendation="Registrar should configure the probation / undertaking policy.",
                    needs_registrar_review=True,
                )
            ]

        rule = _select_probation_undertaking_rule(rules, on_probation=on_probation, at_risk=at_risk)
        policy_ref = rule or rules[0]
        payload = rule.json_value if rule else {}
        applies_to_probation = _bool_or_none(payload.get("applies_to_probation_students"))
        applies_to_at_risk = _bool_or_none(payload.get("applies_to_at_risk_students"))
        applies_to_all = _bool_or_none(payload.get("applies_to_all_students"))
        undertaking_required = _bool_or_none(
            payload.get("undertaking_required", payload.get("probation_undertaking_required"))
        )
        undertaking_timing = payload.get("undertaking_timing") or ""
        special_follow_up_required = _bool_or_none(payload.get("special_follow_up_required"))
        monitoring_required = _bool_or_none(payload.get("monitoring_required"))
        monitoring_body = payload.get("monitoring_body") or ""
        advisory_severity = payload.get("advisory_severity") or ""
        escalation_required = _bool_or_none(payload.get("escalation_required"))

        data_used = {
            "student_probation_status": "Probation" if on_probation else "At risk" if at_risk else "Clear" if probation_text or context.snapshot_data.get("is_on_probation") is not None else "Unknown",
            "probation_status_text": probation_text,
            "is_on_probation": on_probation,
            "is_at_risk": at_risk,
            "applies_to_probation_students": applies_to_probation,
            "applies_to_at_risk_students": applies_to_at_risk,
            "applies_to_all_students": applies_to_all,
            "undertaking_required": undertaking_required,
            "undertaking_timing": undertaking_timing,
            "undertaking_note": payload.get("undertaking_note") or "",
            "special_follow_up_required": special_follow_up_required,
            "monitoring_required": monitoring_required,
            "monitoring_body": monitoring_body,
            "follow_up_note": payload.get("follow_up_note") or "",
            "advisory_severity": advisory_severity,
            "escalation_required": escalation_required,
            "escalation_note": payload.get("escalation_note") or "",
            "scope_label": payload.get("scope_label") or (rule.scope_value if rule else ""),
            "probation_scope_code": payload.get("probation_scope_code") or "",
        }
        source = f"{policy_ref.rule_definition.code}:{policy_ref.pk}" if policy_ref else "probation_undertaking:none"

        has_explicit_probation_signal = bool(probation_text) or bool(context.snapshot_data.get("is_on_probation"))
        if not has_explicit_probation_signal and cgpa is None and sem_gpa is None:
            reasoning = "No explicit probation indicator or deterministic at-risk signal is available in the current student snapshot."
            data_used.update({"probation_evaluation_status": "PENDING", "probation_display": "Pending", "reasoning_text": reasoning})
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="Probation status cannot be determined safely.",
                    detailed_reason=reasoning,
                    data_used=data_used,
                    source_rule_reference=source,
                    recommendation="Import or confirm the student's probation indicator before relying on this rule.",
                    needs_registrar_review=policy_ref.needs_review,
                )
            ]

        if on_probation:
            if not rule:
                reasoning = "The student is on probation, but no active policy row applies to probation students."
                data_used.update({"probation_evaluation_status": "PENDING", "probation_display": "Pending", "reasoning_text": reasoning})
                return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Probation policy row missing.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Add or activate a probation policy row that applies to probation students.", needs_registrar_review=True)]
            if applies_to_probation is False:
                reasoning = "The matched policy row does not apply to probation students."
                data_used.update({"probation_evaluation_status": "PENDING", "probation_display": "Pending", "reasoning_text": reasoning})
                return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Probation policy applicability is incomplete.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Adjust the policy row so it explicitly covers probation students.", needs_registrar_review=True)]
            if undertaking_required is None or special_follow_up_required is None or monitoring_required is None or not monitoring_body or not advisory_severity:
                reasoning = "The student is explicitly on probation, but the active policy row is missing one or more undertaking, follow-up, monitoring, or severity fields."
                data_used.update({"probation_evaluation_status": "PENDING", "probation_display": "Pending", "reasoning_text": reasoning})
                return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Probation policy is incomplete.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Complete the probation policy fields before using this result operationally.", needs_registrar_review=True)]
            reasoning = payload.get("note") or "The student is on probation. The active policy requires an undertaking (where configured) and monitoring by the Student Progression Committee."
            data_used.update({"probation_evaluation_status": "ON_PROBATION", "probation_display": "On probation", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="WARN", allowed=False if undertaking_required else True, short_reason="The student is on probation and requires structured follow-up.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Collect the required undertaking and continue the configured probation follow-up and monitoring.", needs_registrar_review=rule.needs_review, severity=advisory_severity)]

        if at_risk:
            if not rule:
                reasoning = "The student is at risk by GPA, but no active policy row applies to at-risk (non-probation) students."
                data_used.update({"probation_evaluation_status": "PENDING", "probation_display": "Pending", "reasoning_text": reasoning})
                return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="At-risk policy row missing.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Add or activate an at-risk monitoring policy row.", needs_registrar_review=True)]
            if applies_to_at_risk is False and applies_to_all is not True:
                reasoning = "The student is deterministically at risk from current academic indicators, but the matched policy row does not explicitly apply to at-risk students."
                data_used.update({"probation_evaluation_status": "PENDING", "probation_display": "Pending", "reasoning_text": reasoning})
                return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="At-risk policy applicability is incomplete.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Update the policy row if at-risk students should be covered.", needs_registrar_review=True)]
            reasoning = payload.get("follow_up_note") or payload.get("note") or "The student is not on probation, but GPA indicators place the student in an at-risk category monitored by the Student Progression Committee."
            data_used.update({"probation_evaluation_status": "AT_RISK", "probation_display": "At risk", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="WARN", allowed=None, short_reason="The student is currently at risk.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Monitor the student under the configured at-risk follow-up path.", needs_registrar_review=rule.needs_review, severity=advisory_severity or "medium")]

        reasoning = "The student is not marked as on probation and no deterministic at-risk trigger is active in the current imported data."
        data_used.update({
            "probation_evaluation_status": "CLEAR",
            "probation_display": "Clear",
            "undertaking_required": False if undertaking_required is None else undertaking_required,
            "special_follow_up_required": False if special_follow_up_required is None else special_follow_up_required,
            "monitoring_required": False if monitoring_required is None else monitoring_required,
            "reasoning_text": reasoning,
        })
        return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="INFO", allowed=True, short_reason="No probation or at-risk intervention is currently triggered.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="No probation-specific action is required at this time.", needs_registrar_review=policy_ref.needs_review)]


class WithdrawalEvaluator(BaseEvaluator):
    rule_code = "withdrawal_allowance"
    rule_label = "Can withdraw another course?"
    category = "withdrawal"

    def evaluate(self, context, previous_results):
        rules = list(
            context.policy_version.rule_values.filter(
                rule_definition__group__code="withdrawal",
                active=True,
            ).order_by("display_order", "id")
        ) if context.policy_version else []

        current_level = context.current_level_key or ""
        special_scope_code = (
            context.simulation_overrides.get("withdrawal_special_scope_code")
            or context.snapshot_data.get("withdrawal_special_scope_code")
            or ""
        )
        current_term_label = normalize_term_label(context.snapshot_data.get("current_semester_label"))
        current_term_row = resolve_term_row(context.snapshot_data.get("current_semester_label"))
        current_term_code = (current_term_row.term_code if current_term_row else (current_term_label.split(" ", 1)[1].upper() if current_term_label and " " in current_term_label else ""))
        applicable_rule = None

        if special_scope_code:
            applicable_rule = next(
                (
                    rule for rule in rules
                    if (rule.json_value or {}).get("special_scope_code") == special_scope_code
                ),
                None,
            )
        if applicable_rule is None:
            applicable_rule = next(
                (
                    rule for rule in rules
                    if _normalize_level((rule.json_value or {}).get("level_or_scope")) == current_level
                ),
                None,
            )

        if not applicable_rule:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="INFO",
                    allowed=None,
                    short_reason="No withdrawal rule applies.",
                    detailed_reason="The active policy does not contain a withdrawal row that matches this student's current level or special scope.",
                    data_used={
                        "current_level": current_level,
                        "special_scope_code": special_scope_code or None,
                        "withdrawal_status": "NO_RULE",
                        "withdrawal_display": "No rule",
                    },
                    source_rule_reference="withdrawal",
                    recommendation="Registrar should confirm whether a withdrawal rule row is needed for this level or scope.",
                    needs_registrar_review=True,
                )
            ]

        payload = applicable_rule.json_value or {}
        source = f"{applicable_rule.rule_definition.code}:{applicable_rule.pk}"
        max_withdrawals = _int_or_none(payload.get("maximum_withdrawals_allowed"))
        deadline_week = _int_or_none(payload.get("withdrawal_deadline_week"))
        limit_basis = payload.get("limit_basis") or ""
        applies_in_fall = _bool_or_none(payload.get("applies_in_fall"))
        applies_in_spring = _bool_or_none(payload.get("applies_in_spring"))
        applies_in_summer = _bool_or_none(payload.get("applies_in_summer"))
        mixed_level_blocked = _bool_or_none(payload.get("mixed_level_lower_course_withdrawal_blocked"))
        is_mixed_lower_course_attempt = bool(
            context.simulation_overrides.get("is_withdrawing_lower_mixed_level_course")
            or context.snapshot_data.get("is_withdrawing_lower_mixed_level_course")
        )
        level_mixing_result = next((item for item in previous_results if item.rule_code == "level_mixing"), None)

        withdrawals_used = context.simulation_overrides.get("withdrawal_count")
        if withdrawals_used in ("", None):
            if context.course_attempts:
                withdrawals_used = sum(1 for attempt in context.course_attempts if attempt.withdrawn)
            else:
                withdrawals_used = None
        withdrawals_used = _int_or_none(withdrawals_used)
        withdrawals_remaining = max_withdrawals - withdrawals_used if max_withdrawals is not None and withdrawals_used is not None else None

        term_applies = None
        term_scope_label = "Pending current term"
        if current_term_code == "FALL":
            term_applies = applies_in_fall
            term_scope_label = "Fall"
        elif current_term_code == "SPRING":
            term_applies = applies_in_spring
            term_scope_label = "Spring"
        elif current_term_code == "SUMMER":
            term_applies = applies_in_summer
            term_scope_label = "Summer"

        deadline_applicability = (
            f"Week {deadline_week} in {term_scope_label}"
            if deadline_week is not None and current_term_code
            else f"Week {deadline_week}" if deadline_week is not None else "Not configured"
        )
        mixed_level_restriction_status = "NOT_APPLICABLE"
        if mixed_level_blocked:
            if is_mixed_lower_course_attempt:
                mixed_level_restriction_status = "BLOCKED"
            elif level_mixing_result and level_mixing_result.data_used.get("level_mixing_status") == "ALLOWED":
                mixed_level_restriction_status = "CONFIGURED"
            else:
                mixed_level_restriction_status = "PENDING"

        data_used = {
            "current_level": current_level,
            "applicable_withdrawal_scope": payload.get("level_or_scope") or applicable_rule.scope_value,
            "limit_basis": limit_basis or None,
            "special_scope_code": payload.get("special_scope_code") or None,
            "maximum_withdrawals_allowed": max_withdrawals,
            "withdrawals_used": withdrawals_used,
            "withdrawals_remaining": withdrawals_remaining,
            "deadline_week": deadline_week,
            "deadline_applicability": deadline_applicability,
            "withdrawal_deadline_display": deadline_applicability,
            "current_term": current_term_label or None,
            "current_term_code": current_term_code or None,
            "term_rule_applies": term_applies,
            "mixed_level_restriction_status": mixed_level_restriction_status,
            "mixed_level_lower_course_withdrawal_blocked": mixed_level_blocked,
            "restriction_note": payload.get("restriction_note") or "",
            "approval_mode": payload.get("approval_mode") or "",
            "approval_note": payload.get("approval_note") or "",
        }

        if max_withdrawals is None:
            reasoning = "The active withdrawal policy row does not define the maximum allowed withdrawals."
            data_used.update({"withdrawal_status": "PENDING", "withdrawal_display": "Pending", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Withdrawal threshold is not configured.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Registrar should complete the withdrawal threshold before this rule can be used deterministically.", needs_registrar_review=True)]

        if mixed_level_restriction_status == "BLOCKED":
            reasoning = payload.get("restriction_note") or "The active policy blocks withdrawal of the lower-level mixed course in this mixed-level situation."
            data_used.update({"withdrawal_status": "NOT_ALLOWED", "withdrawal_display": "Not allowed", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="BLOCK", allowed=False, short_reason="Mixed-level withdrawal is blocked.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Do not advise withdrawal of the lower-level mixed course under the active policy.", needs_registrar_review=applicable_rule.needs_review)]

        if term_applies is False:
            reasoning = f"The active policy row does not allow the default withdrawal rule in {term_scope_label.title()}."
            data_used.update({"withdrawal_status": "NOT_ALLOWED", "withdrawal_display": "Not allowed", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="BLOCK", allowed=False, short_reason="Withdrawal is not available in this term.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Do not advise a standard withdrawal in this term without a separately configured policy exception.", needs_registrar_review=applicable_rule.needs_review)]

        if withdrawals_used is None:
            reasoning = "A reliable withdrawal-history total is not available yet, so the remaining withdrawal allowance cannot be confirmed."
            data_used.update({"withdrawal_status": "PENDING", "withdrawal_display": "Pending", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Withdrawal history is incomplete.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Complete the withdrawal-history data before using this rule as a firm advising decision.", needs_registrar_review=applicable_rule.needs_review)]

        if withdrawals_used >= max_withdrawals:
            reasoning = f"The student has {withdrawals_used} recorded withdrawals, meeting or exceeding the allowed maximum of {max_withdrawals} for the applicable scope."
            data_used.update({"withdrawal_status": "NOT_ALLOWED", "withdrawal_display": "Not allowed", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="BLOCK", allowed=False, short_reason="Withdrawal limit has been reached.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Do not advise another withdrawal unless a formal exception path is confirmed.", needs_registrar_review=applicable_rule.needs_review)]

        if current_term_code in {"FALL", "SPRING"} and deadline_week is not None:
            reasoning = f"The student appears to have {withdrawals_remaining} withdrawal slot(s) remaining under the active scope, but the week-{deadline_week} timing rule cannot be confirmed because no current academic week is stored in the advising snapshot."
            if mixed_level_restriction_status == "CONFIGURED":
                reasoning += f" {payload.get('restriction_note') or 'A mixed-level lower-course restriction is configured and should be checked at course level.'}"
            data_used.update({"withdrawal_status": "LIMITED", "withdrawal_display": "Limited", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="INFO", allowed=True, short_reason="Withdrawal appears available but still needs timing confirmation.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Confirm the current academic week and any course-level mixed-level restriction before finalizing the withdrawal advice.", needs_registrar_review=applicable_rule.needs_review)]

        if not current_term_code:
            reasoning = f"The student appears to have {withdrawals_remaining} withdrawal slot(s) remaining, but the current term could not be resolved so semester applicability cannot be confirmed."
            data_used.update({"withdrawal_status": "PENDING", "withdrawal_display": "Pending", "reasoning_text": reasoning})
            return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="UNKNOWN", allowed=None, short_reason="Current term is missing for withdrawal timing.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Provide the current term label to complete the withdrawal timing check.", needs_registrar_review=applicable_rule.needs_review)]

        reasoning = f"The student has {withdrawals_used} recorded withdrawals and {withdrawals_remaining} remaining under the active {payload.get('level_or_scope') or applicable_rule.scope_value} scope."
        data_used.update({"withdrawal_status": "ALLOWED", "withdrawal_display": "Allowed", "reasoning_text": reasoning})
        return [_make_result(context=context, rule_code=self.rule_code, rule_label=self.rule_label, category=self.category, status="PASS", allowed=True, short_reason="Withdrawal appears available under the active policy.", detailed_reason=reasoning, data_used=data_used, source_rule_reference=source, recommendation="Document the withdrawal under the active scope and confirm any remaining operational checks.", needs_registrar_review=applicable_rule.needs_review)]


class PostponementEvaluator(BaseEvaluator):
    rule_code = "postponement_allowance"
    rule_label = "Can postpone?"
    category = "postponement"

    def evaluate(self, context, previous_results):
        policy_values = PolicyResolver().group_values("postponement")
        current_level = context.current_level_key
        applicable_rule = next(
            (
                value
                for value in policy_values
                if _normalize_level((value.json_value or {}).get("level_or_scope") or value.scope_value) == current_level
            ),
            None,
        )
        if applicable_rule is None:
            applicable_rule = next(
                (
                    value
                    for value in policy_values
                    if ((value.json_value or {}).get("level_or_scope") or value.scope_value or "").strip().lower() == "general"
                ),
                None,
            )

        if not applicable_rule:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="INFO",
                    allowed=None,
                    short_reason="No postponement rule is configured.",
                    detailed_reason="The active policy does not contain a postponement rule row for this student scope yet.",
                    data_used={
                        "current_level": current_level,
                        "postponement_status": "NO_RULE",
                        "postponement_display": "No rule",
                    },
                    source_rule_reference="postponement",
                    recommendation="Registrar should configure a postponement rule row for this scope.",
                    needs_registrar_review=True,
                )
            ]

        payload = applicable_rule.json_value or {}
        maximum_standard_postponements = payload.get("maximum_standard_postponements")
        postponement_count = context.simulation_overrides.get(
            "postponement_count",
            context.snapshot_data.get("postponement_count"),
        )
        current_term_label = normalize_term_label(context.snapshot_data.get("current_semester_label"))
        current_term_row = resolve_term_row(context.snapshot_data.get("current_semester_label"))
        current_term_code = (current_term_row.term_code if current_term_row else "").upper()
        term_applicability_map = {
            "FALL": _bool_or_none(payload.get("applies_in_fall")),
            "SPRING": _bool_or_none(payload.get("applies_in_spring")),
            "SUMMER": _bool_or_none(payload.get("applies_in_summer")),
        }
        current_term_applies = term_applicability_map.get(current_term_code) if current_term_code else None
        counts_toward_study_duration = _bool_or_none(payload.get("counts_toward_maximum_study_duration"))
        exceptional_route = _bool_or_none(payload.get("exceptional_third_postponement_allowed"))
        next_status_update_required = _bool_or_none(payload.get("next_semester_status_update_required"))
        allowance_paid = _bool_or_none(payload.get("allowance_paid_during_postponement"))
        data_used = {
            "current_level": current_level,
            "applicable_postponement_scope": payload.get("level_or_scope") or applicable_rule.scope_value or "General",
            "maximum_standard_postponements": maximum_standard_postponements,
            "postponements_used": None if postponement_count in ("", None) else int(postponement_count),
            "postponements_remaining": None,
            "postponement_deadline_week": payload.get("postponement_deadline_week"),
            "postponement_deadline_display": (
                f"Week {payload.get('postponement_deadline_week')}"
                if payload.get("postponement_deadline_week") not in ("", None)
                else "—"
            ),
            "deadline_applicability": self._deadline_applicability_display(
                deadline_week=payload.get("postponement_deadline_week"),
                applies_in_fall=term_applicability_map["FALL"],
                applies_in_spring=term_applicability_map["SPRING"],
                applies_in_summer=term_applicability_map["SUMMER"],
                current_term_label=current_term_label,
                current_term_code=current_term_code,
            ),
            "allows_consecutive_postponements": _bool_or_none(payload.get("allows_consecutive_postponements")),
            "allows_nonconsecutive_postponements": _bool_or_none(payload.get("allows_nonconsecutive_postponements")),
            "limit_basis": payload.get("limit_basis") or "",
            "exceptional_third_postponement_allowed": exceptional_route,
            "exceptional_circumstances_required": _bool_or_none(payload.get("exceptional_circumstances_required")),
            "exceptional_approval_body": payload.get("exceptional_approval_body") or "",
            "allowance_paid_during_postponement": allowance_paid,
            "next_semester_status_update_required": next_status_update_required,
            "counts_toward_study_duration": counts_toward_study_duration,
            "study_duration_effect": (
                "Counts toward the maximum study duration."
                if counts_toward_study_duration is True
                else "Does not count toward the maximum study duration."
                if counts_toward_study_duration is False
                else "Study-duration impact is not fully configured."
            ),
            "reasoning_text": "",
        }
        source = f"{applicable_rule.rule_definition.code}:{applicable_rule.pk}"

        if maximum_standard_postponements in ("", None):
            data_used.update(
                {
                    "postponement_status": "PENDING",
                    "postponement_display": "Pending",
                    "reasoning_text": "The active postponement policy row does not define the standard postponement limit yet.",
                }
            )
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="Postponement threshold is not configured.",
                    detailed_reason=data_used["reasoning_text"],
                    data_used=data_used,
                    source_rule_reference=source,
                    recommendation="Registrar should complete the postponement limit and conditions.",
                    needs_registrar_review=True,
                )
            ]

        if current_term_code and current_term_applies is False:
            reasoning = (
                f"The active policy row does not allow standard postponement in {current_term_label or current_term_code.title()}."
            )
            data_used.update(
                {
                    "postponement_status": "NOT_ALLOWED",
                    "postponement_display": "Not allowed",
                    "reasoning_text": reasoning,
                }
            )
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="BLOCK",
                    allowed=False,
                    short_reason="Postponement is not available in the current term scope.",
                    detailed_reason=reasoning,
                    data_used=data_used,
                    source_rule_reference=source,
                    recommendation="Use a configured term scope or registrar-approved exception path instead of standard postponement.",
                    needs_registrar_review=applicable_rule.needs_review,
                )
            ]

        if postponement_count in ("", None):
            reasoning = (
                "The active policy says postponement is available only during the first 10 weeks, allows two standard postponements across the university study period, and may allow an exceptional third postponement through the Branch Council. "
                "However, the current data model does not yet provide a reliable postponement-history count for this student."
            )
            data_used.update(
                {
                    "postponement_status": "PENDING",
                    "postponement_display": "Pending",
                    "reasoning_text": reasoning,
                }
            )
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="Postponement history is not available yet.",
                    detailed_reason=reasoning,
                    data_used=data_used,
                    source_rule_reference=source,
                    recommendation="Confirm the student’s postponement history before advising a standard or exceptional postponement.",
                    needs_registrar_review=applicable_rule.needs_review,
                )
            ]

        try:
            used = int(postponement_count)
        except (TypeError, ValueError):
            reasoning = "The available postponement history value is not in a reliable numeric form, so the student’s postponement usage cannot be confirmed safely."
            data_used.update(
                {
                    "postponement_status": "PENDING",
                    "postponement_display": "Pending",
                    "reasoning_text": reasoning,
                    "postponements_used": None,
                    "postponements_remaining": None,
                }
            )
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="Postponement usage could not be interpreted safely.",
                    detailed_reason=reasoning,
                    data_used=data_used,
                    source_rule_reference=source,
                    recommendation="Correct the postponement-history value before using the policy limit.",
                    needs_registrar_review=True,
                )
            ]
        limit = int(maximum_standard_postponements)
        remaining = max(limit - used, 0)
        data_used["postponements_used"] = used
        data_used["postponements_remaining"] = remaining

        if used < limit:
            reasoning = (
                f"The student has {used} recorded postponements, below the standard limit of {limit}. "
                f"Standard postponement remains available, subject to the week {payload.get('postponement_deadline_week') or '—'} timing rule and operational conditions."
            )
            data_used.update(
                {
                    "postponement_status": "ALLOWED",
                    "postponement_display": "Allowed",
                    "reasoning_text": reasoning,
                }
            )
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="PASS",
                    allowed=True,
                    short_reason="Standard postponement appears available.",
                    detailed_reason=reasoning,
                    data_used=data_used,
                    source_rule_reference=source,
                    recommendation="Confirm the timing window and operational conditions before recording the postponement.",
                    needs_registrar_review=applicable_rule.needs_review,
                )
            ]

        if used == limit and exceptional_route:
            reasoning = (
                f"The student has already used the standard postponement limit of {limit}. "
                "A third postponement is only available through the exceptional-circumstances route and requires the configured approval body."
            )
            data_used.update(
                {
                    "postponement_status": "EXCEPTION_ROUTE",
                    "postponement_display": "Exception route",
                    "reasoning_text": reasoning,
                }
            )
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="WARN",
                    allowed=False,
                    short_reason="Only the exceptional postponement route remains.",
                    detailed_reason=reasoning,
                    data_used=data_used,
                    source_rule_reference=source,
                    recommendation="Escalate the case through the exceptional postponement route if exceptional circumstances are documented.",
                    needs_registrar_review=True,
                )
            ]

        reasoning = (
            f"The student has {used} recorded postponements, which is beyond the standard limit of {limit}, and no valid postponement route remains under the active policy."
        )
        data_used.update(
            {
                "postponement_status": "NOT_ALLOWED",
                "postponement_display": "Not allowed",
                "reasoning_text": reasoning,
            }
        )
        return [
            _make_result(
                context=context,
                rule_code=self.rule_code,
                rule_label=self.rule_label,
                category=self.category,
                status="BLOCK",
                allowed=False,
                short_reason="Postponement is not allowed under the active limit.",
                detailed_reason=reasoning,
                data_used=data_used,
                source_rule_reference=source,
                recommendation="Do not advise another postponement unless the policy is revised or a separately approved route exists.",
                needs_registrar_review=applicable_rule.needs_review,
            )
        ]

    @staticmethod
    def _deadline_applicability_display(*, deadline_week, applies_in_fall, applies_in_spring, applies_in_summer, current_term_label, current_term_code):
        enabled_terms = []
        if applies_in_fall is True:
            enabled_terms.append("Fall")
        if applies_in_spring is True:
            enabled_terms.append("Spring")
        if applies_in_summer is True:
            enabled_terms.append("Summer")
        enabled_text = ", ".join(enabled_terms) if enabled_terms else "No configured term scope"
        deadline_text = f"Week {deadline_week}" if deadline_week not in ("", None) else "Configured deadline"
        if current_term_code:
            status_text = "applies" if {"FALL": applies_in_fall, "SPRING": applies_in_spring, "SUMMER": applies_in_summer}.get(current_term_code) is not False else "does not apply"
            return f"{deadline_text} window in {enabled_text}; current term {current_term_label or current_term_code.title()} {status_text}."
        return f"{deadline_text} window in {enabled_text}; current term applicability is not yet confirmed."


class RepeatImprovementEvaluator(BaseEvaluator):
    rule_code = "repeat_to_improve"
    rule_label = "Can repeat to improve?"
    category = "repeat"

    def evaluate(self, context, previous_results):
        rule = PolicyResolver().first_group_value("repeat_to_improve")
        if not rule:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="INFO",
                    allowed=None,
                    short_reason="No repeat-to-improve rule is configured.",
                    detailed_reason="The active policy does not contain a repeat-to-improve rule row.",
                    data_used={
                        "repeat_to_improve_status": "NO_RULE",
                        "repeat_to_improve_display": "No rule",
                        "repeat_allowed": None,
                        "approval_required": None,
                        "undertaking_required": None,
                        "repeated_passed_course_withdrawal_blocked": None,
                        "passed_course_count": sum(1 for attempt in context.latest_attempt_by_course.values() if attempt.passed),
                        "repeated_course_count": sum(1 for attempts in Counter(attempt.course_code for attempt in context.course_attempts if attempt.course_code).values() if attempts > 1),
                    },
                    source_rule_reference="repeat_to_improve",
                    recommendation="Registrar should configure the repeat-to-improve policy.",
                    needs_registrar_review=True,
                )
            ]
        payload = rule.json_value or {}
        repeat_allowed = _bool_or_none(payload.get("repeat_passed_course_allowed"))
        undertaking_required = _bool_or_none(payload.get("undertaking_required"))
        approval_required = _bool_or_none(payload.get("approval_required"))
        withdrawal_blocked = _bool_or_none(payload.get("repeated_passed_course_withdrawal_blocked"))
        passed_course_count = sum(1 for attempt in context.latest_attempt_by_course.values() if attempt.passed)
        repeated_course_count = sum(1 for attempts in Counter(attempt.course_code for attempt in context.course_attempts if attempt.course_code).values() if attempts > 1)
        repeat_to_improve_relevant = repeated_course_count >= 1
        data_used = {
            "target_courses": [course.code for course in context.target_courses],
            "repeat_passed_course_allowed": repeat_allowed,
            "repeat_allowed": repeat_allowed,
            "undertaking_required": undertaking_required,
            "approval_required": approval_required,
            "repeated_passed_course_withdrawal_blocked": withdrawal_blocked,
            "passed_course_count": passed_course_count,
            "repeated_course_count": repeated_course_count,
            "repeat_to_improve_relevant": repeat_to_improve_relevant,
            "student_id": context.student.student_id,
        }
        source = f"{rule.rule_definition.code}:{rule.pk}"
        if repeat_allowed is None:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="Repeat-to-improve is not fully configured.",
                    detailed_reason="The active policy does not yet say whether repeating a passed course is allowed.",
                    data_used={**data_used, "repeat_to_improve_status": "PENDING", "repeat_to_improve_display": "Pending"},
                    source_rule_reference=source,
                    recommendation="Registrar should confirm the repeat-to-improve allowance.",
                    needs_registrar_review=True,
                )
            ]

        if repeat_allowed is False:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="BLOCK",
                    allowed=False,
                    short_reason="Repeat-to-improve is not allowed.",
                    detailed_reason="The active policy does not allow passed courses to be repeated for improvement.",
                    data_used={**data_used, "repeat_to_improve_status": "NOT_ALLOWED", "repeat_to_improve_display": "Not allowed"},
                    source_rule_reference=source,
                    recommendation="Do not advise repeat-to-improve under the active policy.",
                    needs_registrar_review=rule.needs_review,
                )
            ]

        if approval_required is None or undertaking_required is None or withdrawal_blocked is None:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="Repeat-to-improve requirements are incomplete.",
                    detailed_reason="The active policy allows repeat-to-improve, but the approval, undertaking, or withdrawal-consequence fields are not fully configured yet.",
                    data_used={**data_used, "repeat_to_improve_status": "PENDING", "repeat_to_improve_display": "Pending"},
                    source_rule_reference=source,
                    recommendation="Registrar should complete the repeat-to-improve policy fields.",
                    needs_registrar_review=True,
                )
            ]

        repeat_status = "ALLOWED_WITH_APPROVAL"
        repeat_display = "Allowed with approval"
        recommendation = "Repeat-to-improve is allowed under the active policy."
        if approval_required and undertaking_required:
            repeat_status = "ALLOWED_WITH_APPROVAL_AND_UNDERTAKING"
            repeat_display = "Allowed with approval and undertaking"
            recommendation = "Repeat-to-improve is allowed, but approval and an undertaking are both required."
        elif approval_required:
            repeat_status = "ALLOWED_WITH_APPROVAL"
            repeat_display = "Allowed with approval"
            recommendation = "Repeat-to-improve is allowed, but approval is required."
        elif undertaking_required:
            repeat_status = "ALLOWED_WITH_UNDERTAKING"
            repeat_display = "Allowed with undertaking"
            recommendation = "Repeat-to-improve is allowed, but an undertaking is required."
        else:
            repeat_status = "ALLOWED"
            repeat_display = "Allowed"

        base_reasoning = "This is a student-level repeat-to-improve advisory result based on the active policy row. Course-specific approval logic can be evaluated later when target courses are selected."
        withdrawal_extra = ""
        if withdrawal_blocked is True and repeat_to_improve_relevant:
            withdrawal_extra = " A repeated passed course taken for CGPA improvement cannot be dropped or withdrawn; a withdrawal would appear as W on the transcript."
        reasoning_text = base_reasoning + withdrawal_extra

        return [
            _make_result(
                context=context,
                rule_code=self.rule_code,
                rule_label=self.rule_label,
                category=self.category,
                status="INFO",
                allowed=True,
                short_reason="Repeat-to-improve is allowed under the active policy.",
                detailed_reason=reasoning_text,
                data_used={
                    **data_used,
                    "repeat_to_improve_status": repeat_status,
                    "repeat_to_improve_display": repeat_display,
                    "reasoning_text": reasoning_text,
                },
                source_rule_reference=source,
                recommendation=recommendation,
                needs_registrar_review=rule.needs_review,
            )
        ]


class PrerequisiteEvaluator(BaseEvaluator):
    rule_code = "prerequisite_coreg"
    rule_label = "Prerequisite / co-registration status?"
    category = "prerequisite"

    def evaluate(self, context, previous_results):
        rule = PolicyResolver().first_group_value("prerequisite_coreg")
        if not context.target_courses:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="UNKNOWN",
                    allowed=None,
                    short_reason="Awaiting candidate course selection.",
                    detailed_reason="Prerequisite and co-registration checks become active when a proposed target course list is supplied.",
                    data_used={
                        "prerequisite_coreg_status": "PENDING",
                        "prerequisite_coreg_display": "Pending",
                        "candidate_course_results": [],
                        "issue_count": 0,
                        "same_semester_exception_count": 0,
                        "pairing_issue_count": 0,
                        "approval_required_count": 0,
                        "reasoning_text": "Awaiting candidate course selection.",
                    },
                    source_rule_reference="prerequisite_coreg",
                    recommendation="Provide a proposed target course list to evaluate prerequisite feasibility.",
                )
            ]
        if not rule:
            return [
                _make_result(
                    context=context,
                    rule_code=self.rule_code,
                    rule_label=self.rule_label,
                    category=self.category,
                    status="INFO",
                    allowed=None,
                    short_reason="No prerequisite policy row is configured.",
                    detailed_reason="The active policy does not define same-semester exceptions or theory/practical pairing behavior.",
                    data_used={
                        "prerequisite_coreg_status": "NO_RULE",
                        "prerequisite_coreg_display": "No rule",
                        "target_courses": [course.code for course in context.target_courses],
                        "candidate_course_results": [],
                        "issue_count": 0,
                        "same_semester_exception_count": 0,
                        "pairing_issue_count": 0,
                        "approval_required_count": 0,
                        "reasoning_text": "No prerequisite / co-registration policy row is configured.",
                    },
                    source_rule_reference="prerequisite_coreg",
                    recommendation="Registrar should complete the prerequisite/co-registration rule row.",
                    needs_registrar_review=True,
                )
            ]

        payload = rule.json_value or {}
        same_sem_allowed = _bool_or_none(payload.get("same_semester_prerequisite_exception_allowed"))
        attempted_before_required = _bool_or_none(payload.get("prerequisite_must_have_been_attempted_before"))
        failed_before_required = _bool_or_none(payload.get("prerequisite_must_be_failed_or_not_passed"))
        pair_together = _bool_or_none(payload.get("theory_practical_pairing_required"))
        special_approval_required = _bool_or_none(payload.get("special_approval_required"))
        approval_scope = payload.get("approval_scope") or ""
        pairing_mode = payload.get("pairing_enforcement_mode") or "advisory_only"
        block_invalid_selection = _bool_or_none(payload.get("block_invalid_prerequisite_selection"))
        warn_on_missing_pair = _bool_or_none(payload.get("warn_on_missing_theory_practical_pair"))
        target_codes = {course.code for course in context.target_courses}
        source = f"{rule.rule_definition.code}:{rule.pk}"
        from apps.advising.course_equivalencies import canonicalize_advising_course_code

        attempts_by_course: dict[str, list] = {}
        for attempt in context.course_attempts:
            attempts_by_course.setdefault(canonicalize_advising_course_code(attempt.course_code), []).append(attempt)
        passed_codes = {code for code, attempt in context.latest_attempt_by_course.items() if attempt.passed}
        target_meta_map = {
            meta.course.code: meta
            for meta in CourseAdvisingMeta.objects.filter(course__in=context.target_courses).select_related("course")
        }
        pairing_group_names = {
            meta.theory_practical_pairing_group
            for meta in target_meta_map.values()
            if meta.theory_practical_pairing_group
        }
        pairing_group_map: dict[str, list[CourseAdvisingMeta]] = {}
        if pairing_group_names:
            for meta in CourseAdvisingMeta.objects.filter(
                theory_practical_pairing_group__in=pairing_group_names
            ).select_related("course"):
                pairing_group_map.setdefault(meta.theory_practical_pairing_group, []).append(meta)

        candidate_results = []
        issue_count = 0
        same_semester_exception_count = 0
        pairing_issue_count = 0
        approval_required_count = 0
        blocked_courses = []
        warning_courses = []
        exception_courses = []

        for target in context.target_courses:
            missing_prereqs = []
            same_semester_exceptions = []
            attempt_condition_met = True
            approval_required = False
            blocking_issue = False
            pairing_status = "NOT_APPLICABLE"
            missing_pair_course_codes = []
            reasoning_parts = []

            for prereq in target.prerequisites.all():
                prereq_cc = canonicalize_advising_course_code(prereq.code)
                attempt = context.latest_attempt_by_course.get(prereq_cc)
                if attempt and attempt.passed:
                    continue
                historical_attempts = attempts_by_course.get(prereq_cc, [])
                has_attempted_before = bool(historical_attempts)
                has_passed_before = any(item.passed for item in historical_attempts)
                prereq_attempt_condition_met = True
                if attempted_before_required is True and not has_attempted_before:
                    prereq_attempt_condition_met = False
                if failed_before_required is True and (not has_attempted_before or has_passed_before):
                    prereq_attempt_condition_met = False
                attempt_condition_met = attempt_condition_met and prereq_attempt_condition_met

                if prereq.code in target_codes and same_sem_allowed and prereq_attempt_condition_met:
                    same_semester_exceptions.append(prereq.code)
                    same_semester_exception_count += 1
                    exception_courses.append(target.code)
                    if special_approval_required and approval_scope in {"same_semester_prerequisite_exception", "both", ""}:
                        approval_required = True
                    continue
                missing_prereqs.append(prereq.code)

            meta = target_meta_map.get(target.code)
            if pair_together and meta and meta.theory_practical_pairing_group:
                related_metas = [
                    item for item in pairing_group_map.get(meta.theory_practical_pairing_group, [])
                    if item.course.code != target.code
                ]
                for related_meta in related_metas:
                    if related_meta.course.code in target_codes or related_meta.course.code in passed_codes:
                        continue
                    if meta.pairing_role == CourseAdvisingMeta.PAIRING_ROLE_PRACTICAL:
                        if related_meta.pairing_role == CourseAdvisingMeta.PAIRING_ROLE_THEORY:
                            missing_pair_course_codes.append(related_meta.course.code)
                    elif meta.pairing_role == CourseAdvisingMeta.PAIRING_ROLE_THEORY:
                        if related_meta.pairing_role == CourseAdvisingMeta.PAIRING_ROLE_PRACTICAL:
                            missing_pair_course_codes.append(related_meta.course.code)
                    elif meta.pairing_role in {CourseAdvisingMeta.PAIRING_ROLE_NONE, "", CourseAdvisingMeta.PAIRING_ROLE_COMBINED}:
                        missing_pair_course_codes.append(related_meta.course.code)
                if missing_pair_course_codes:
                    pairing_issue_count += 1
                    warning_courses.append(target.code)
                    if pairing_mode == "strict_block" or (pairing_mode == "soft_warning" and warn_on_missing_pair is False):
                        pairing_status = "BLOCKED"
                        blocking_issue = True
                        blocked_courses.append(target.code)
                    else:
                        pairing_status = "WARNING"
                    if special_approval_required and approval_scope in {"pairing_override", "both"}:
                        approval_required = True
                else:
                    pairing_status = "SATISFIED"

            prerequisite_status = "VALID"
            if missing_prereqs:
                prerequisite_status = "BLOCKED"
                blocking_issue = True if block_invalid_selection is not False else blocking_issue
                blocked_courses.append(target.code)
                reasoning_parts.append(f"Missing passed prerequisites: {', '.join(missing_prereqs)}.")
            elif same_semester_exceptions:
                prerequisite_status = "VALID_WITH_EXCEPTION"
                reasoning_parts.append(
                    f"Same-semester prerequisite exception is being used for: {', '.join(same_semester_exceptions)}."
                )
            else:
                reasoning_parts.append("All prerequisite requirements are already satisfied from passed history.")

            if attempted_before_required and same_semester_exceptions:
                reasoning_parts.append("The prerequisite was already attempted before this same-semester exception.")
            if failed_before_required and same_semester_exceptions:
                reasoning_parts.append("The prerequisite was studied before and not passed.")

            if pairing_status == "WARNING":
                reasoning_parts.append(
                    f"Paired theory/practical course is missing: {', '.join(missing_pair_course_codes)}."
                )
            elif pairing_status == "BLOCKED":
                reasoning_parts.append(
                    f"Required theory/practical pair is missing: {', '.join(missing_pair_course_codes)}."
                )

            if approval_required:
                approval_required_count += 1
                reasoning_parts.append("Special approval is required under the active policy.")

            if not reasoning_parts:
                reasoning_parts.append("No prerequisite or pairing issue is active for this course.")

            if blocking_issue or pairing_status == "WARNING":
                issue_count += 1

            candidate_results.append(
                {
                    "course_code": target.code,
                    "prerequisite_status": prerequisite_status,
                    "missing_prerequisites": missing_prereqs,
                    "same_semester_exception_used": bool(same_semester_exceptions),
                    "same_semester_exception_allowed": bool(same_sem_allowed),
                    "prerequisite_attempt_condition_met": attempt_condition_met,
                    "pairing_status": pairing_status,
                    "missing_pair_course_codes": missing_pair_course_codes,
                    "approval_required": approval_required,
                    "blocking_issue": blocking_issue,
                    "reasoning_text": " ".join(reasoning_parts),
                }
            )

        if blocked_courses:
            top_status = "BLOCKED"
            top_display = "Blocked"
            result_status = "BLOCK"
            allowed = False
            short_reason = "One or more candidate courses have prerequisite or pairing issues."
            recommendation = "Remove blocked courses or satisfy the prerequisite and pairing conditions before advising them."
        elif warning_courses:
            top_status = "WARNING"
            top_display = "Warning"
            result_status = "WARN"
            allowed = True
            short_reason = "One or more candidate courses have prerequisite pairing or approval warnings."
            recommendation = "Review the warning details and gather any required approval before finalizing the candidate set."
        elif same_semester_exception_count:
            top_status = "VALID_WITH_EXCEPTION"
            top_display = "Valid with exception"
            result_status = "WARN" if approval_required_count else "PASS"
            allowed = True
            short_reason = "The candidate set is feasible using a same-semester prerequisite exception."
            recommendation = "Confirm the exception conditions and approval path before finalizing the candidate set."
        else:
            top_status = "VALID"
            top_display = "Valid"
            result_status = "PASS"
            allowed = True
            short_reason = "The candidate set is feasible under the active prerequisite policy."
            recommendation = "The current candidate set satisfies the active prerequisite and pairing rules."

        reasoning_bits = []
        if blocked_courses:
            reasoning_bits.append(f"Courses not eligible under prerequisite/pairing rules: {', '.join(sorted(set(blocked_courses)))}.")
        if warning_courses:
            reasoning_bits.append(f"Courses with pairing or advisory warnings: {', '.join(sorted(set(warning_courses)))}.")
        if exception_courses:
            reasoning_bits.append(f"Same-semester prerequisite exceptions are used for: {', '.join(sorted(set(exception_courses)))}.")
        if approval_required_count:
            reasoning_bits.append(f"{approval_required_count} candidate course(s) require approval under the active policy.")
        reasoning_text = " ".join(reasoning_bits) or short_reason

        return [
            _make_result(
                context=context,
                rule_code=self.rule_code,
                rule_label=self.rule_label,
                category=self.category,
                status=result_status,
                allowed=allowed,
                short_reason=short_reason,
                detailed_reason=reasoning_text,
                data_used={
                    "target_courses": [course.code for course in context.target_courses],
                    "prerequisite_coreg_status": top_status,
                    "prerequisite_coreg_display": top_display,
                    "candidate_course_results": candidate_results,
                    "issue_count": issue_count,
                    "same_semester_exception_count": same_semester_exception_count,
                    "pairing_issue_count": pairing_issue_count,
                    "approval_required_count": approval_required_count,
                    "same_semester_prerequisite_exception_allowed": same_sem_allowed,
                    "prerequisite_must_have_been_attempted_before": attempted_before_required,
                    "prerequisite_must_be_failed_or_not_passed": failed_before_required,
                    "theory_practical_pairing_required": pair_together,
                    "pairing_enforcement_mode": pairing_mode,
                    "special_approval_required": special_approval_required,
                    "approval_scope": approval_scope,
                    "approval_route_label": payload.get("approval_route_label") or "",
                    "block_invalid_prerequisite_selection": block_invalid_selection,
                    "warn_on_missing_theory_practical_pair": warn_on_missing_pair,
                    "allow_registrar_override": _bool_or_none(payload.get("allow_registrar_override")),
                    "reasoning_text": reasoning_text,
                },
                source_rule_reference=source,
                recommendation=recommendation,
                needs_registrar_review=rule.needs_review or bool(approval_required_count),
            )
        ]


class OverallStatusAggregator:
    def aggregate(self, *, student_id: str, policy_version_id: int | None, results: list[RuleEvaluationResult], simulation_mode: bool, target_courses: list[str]) -> StudentEvaluationResult:
        counts = Counter(result.status for result in results)
        critical_unknown_categories = {"english", "progression", "mixing", "duration", "undertaking"}
        has_critical_unknown = any(result.status == "UNKNOWN" and result.category in critical_unknown_categories for result in results)
        if counts.get("BLOCK"):
            overall = "BLOCKED"
        elif counts.get("WARN"):
            overall = "WARNING"
        elif has_critical_unknown:
            overall = "NEEDS_REVIEW"
        else:
            overall = "CLEAR"
        top_issues = [result.short_reason for result in results if result.status in {"BLOCK", "WARN", "UNKNOWN"}][:4]
        top_recommendations = []
        for result in results:
            if result.recommendation and result.recommendation not in top_recommendations:
                top_recommendations.append(result.recommendation)
        return StudentEvaluationResult(
            student_id=student_id,
            policy_version_id=policy_version_id,
            overall_status=overall,
            top_issues=top_issues,
            top_recommendations=top_recommendations[:4],
            result_count_by_status=dict(counts),
            results=results,
            evaluated_at=timezone.now(),
            simulation_mode=simulation_mode,
            target_courses=target_courses,
        )


class RuleEvaluationEngine:
    def __init__(self, context_builder: AdvisingContextBuilder | None = None):
        self.context_builder = context_builder or AdvisingContextBuilder()
        self.evaluators: list[BaseEvaluator] = [
            EnglishRequirementEvaluator(),
            ProgressionEvaluator(),
            LevelMixingEvaluator(),
            StudyDurationEvaluator(),
            UndertakingEvaluator(),
            WithdrawalEvaluator(),
            PostponementEvaluator(),
            RepeatImprovementEvaluator(),
            PrerequisiteEvaluator(),
        ]
        self.aggregator = OverallStatusAggregator()

    def evaluate(
        self,
        *,
        student,
        target_course_codes: list[str] | None = None,
        simulation_overrides: dict | None = None,
    ) -> tuple[AdvisingEvaluationContext, StudentEvaluationResult]:
        context = self.context_builder.build(
            student=student,
            target_course_codes=target_course_codes,
            simulation_overrides=simulation_overrides,
        )
        results: list[RuleEvaluationResult] = []
        for evaluator in self.evaluators:
            results.extend(evaluator.evaluate(context, results))
        final = self.aggregator.aggregate(
            student_id=context.student.student_id,
            policy_version_id=context.policy_version.pk if context.policy_version else None,
            results=results,
            simulation_mode=context.simulation_mode,
            target_courses=[course.code for course in context.target_courses],
        )
        return context, final
