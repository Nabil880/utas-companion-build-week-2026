from __future__ import annotations

import hashlib
import inspect
import json
import re
import unicodedata
from collections import defaultdict

from django.conf import settings
from django.utils import timezone

from apps.platform_ai.client import call_openai_chat_json
from apps.platform_ai.errors import AIErrorCode, PlatformAIError

from .ai_cancel import AdvisingAIAborted, is_profile_ai_cancelled
from .ai_privacy import (
    AdvisingIdentifierContext,
    build_advising_ai_privacy_summary,
    build_deidentified_advising_ai_packet,
    identifier_context_for_profile,
    redact_outbound_packet,
    sanitize_ai_output_text,
)
from .ai_prompts import build_prompt_messages, get_prompt_config
from .course_profile_services import course_advising_profile_service
from .models import AdvisingAIOutput, AdvisingAction, AdvisingStudentProfile, StudentProjection


def _clean(value) -> str:
    return " ".join(str(value or "").split()).strip()


# Characters often leaked by small / mis-aligned models or broken UTF-8.
# Includes bidi controls, deprecated Cf marks, variation selectors, and common joiners.
_ZW_RE = re.compile(
    r"[\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad"
    r"\ufe0e\ufe0f\ufdd0-\ufdef\ufffe\uffff]"
)
_PRIVATE_USE_RE = re.compile(r"[\ue000-\uf8ff]")
_REPLACEMENT_RUN_RE = re.compile(r"\ufffd+")
# Collapse accidental doubled words from small models ("warning warning").
_DUP_WORD_RE = re.compile(r"\b([A-Za-z]{3,})\s+\1\b", flags=re.IGNORECASE)


def _sanitize_llm_text(
    value,
    *,
    max_len: int = 8000,
    privacy_ctx: AdvisingIdentifierContext | None = None,
) -> str:
    """Normalize and strip unsafe / garbage text from model JSON string fields."""
    if value is None:
        return ""
    s = str(value)
    if not s.strip():
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = _ZW_RE.sub("", s)
    s = _PRIVATE_USE_RE.sub("", s)
    s = _REPLACEMENT_RUN_RE.sub(" ", s)
    s = re.sub(r"\*\*+\s*\?+\s*\*+", " ", s)
    s = re.sub(r"\?{2,}", " ", s)
    s = " ".join(s.split()).strip()
    prev = None
    while prev != s:
        prev = s
        s = _DUP_WORD_RE.sub(r"\1", s)
    if max_len and len(s) > max_len:
        s = s[: max_len - 1].rsplit(" ", 1)[0] + "…"
    if privacy_ctx is not None:
        s = sanitize_ai_output_text(s, privacy_ctx)
    return s


def _is_usable_bullet(text: str, *, min_len: int = 6) -> bool:
    t = (text or "").strip()
    if len(t) < min_len:
        return False
    # Truncated / headline-only fragments the model sometimes emits
    if t.endswith(("—", "–", "-", ":", "…")) and len(t) < 22:
        return False
    letters = sum(1 for c in t if c.isalpha())
    if letters < max(4, min_len // 3):
        return False
    return True


def _coerce_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        return [_clean(item) for item in value if _clean(item)]
    return [_clean(value)]


def _default_content(output_type: str) -> dict:
    return dict(get_prompt_config(output_type)["default"])


def _openai_client_is_mocked() -> bool:
    try:
        return "unittest.mock" in inspect.getmodule(call_openai_chat_json).__name__
    except Exception:
        return hasattr(call_openai_chat_json, "assert_called")


def _openai_configured() -> bool:
    return (
        bool(getattr(settings, "AI_DEMO_MODE", False))
        or bool((getattr(settings, "OPENAI_API_KEY", None) or "").strip())
        or _openai_client_is_mocked()
    )


def _advising_ai_model() -> str:
    return (getattr(settings, "ADVISING_AI_MODEL", None) or "").strip() or (
        getattr(settings, "PLATFORM_AI_MODEL", None) or "gpt-4o-mini"
    ).strip()


def _advising_ai_timeout() -> int:
    return int(getattr(settings, "ADVISING_AI_TIMEOUT", 120))


def _evaluation_api():
    from .evaluation_persistence import evaluate_student_profile, get_latest_evaluation_run, is_evaluation_stale

    return evaluate_student_profile, get_latest_evaluation_run, is_evaluation_stale


def _evaluation_resolver_api():
    from .evaluation_resolvers import AdvisingContextBuilder, _extract_course_attempts_from_text, _semester_sort_key

    return AdvisingContextBuilder, _extract_course_attempts_from_text, _semester_sort_key


class AdvisingAIRateLimited(Exception):
    """Raised when upstream rejects requests temporarily (e.g. OpenRouter 429)."""


def _shape_and_sanitize_ai_output(
    *,
    output_type: str,
    data: dict,
    privacy_ctx: AdvisingIdentifierContext | None = None,
) -> dict:
    """Clamp to expected keys, sanitize strings, drop unusable list items."""
    cfg = get_prompt_config(output_type)
    base = dict(cfg["default"])
    pctx = privacy_ctx

    def _txt(value, *, max_len: int = 8000) -> str:
        return _sanitize_llm_text(value, max_len=max_len, privacy_ctx=pctx)

    if output_type == AdvisingAIOutput.TYPE_STUDENT_INSIGHT:
        base["insight_summary"] = _txt(data.get("insight_summary") or data.get("summary") or "", max_len=4000)
        for key in ("strengths", "focus_areas", "trend_notes"):
            if key == "strengths":
                merged_s: list = []
                if data.get("strength_label"):
                    merged_s.append(data.get("strength_label"))
                if isinstance(data.get("strengths"), list):
                    merged_s.extend(data.get("strengths") or [])
                raw_list = merged_s if merged_s else data.get("strengths")
            elif key == "focus_areas":
                merged: list = []
                if data.get("focus_label"):
                    merged.append(data.get("focus_label"))
                if isinstance(data.get("focus_areas"), list):
                    merged.extend(data.get("focus_areas") or [])
                if isinstance(data.get("weaknesses"), list):
                    merged.extend(data.get("weaknesses") or [])
                raw_list = merged if merged else (data.get("focus_areas") or data.get("weaknesses"))
            elif key == "trend_notes":
                merged_t: list = []
                if data.get("trend_label"):
                    merged_t.append(data.get("trend_label"))
                if isinstance(data.get("trend_notes"), list):
                    merged_t.extend(data.get("trend_notes") or [])
                raw_list = merged_t if merged_t else data.get("trend_notes")
            else:
                raw_list = data.get(key)
            items: list[str] = []
            if isinstance(raw_list, list):
                for item in raw_list:
                    s = _txt(item, max_len=600)
                    if _is_usable_bullet(s, min_len=6):
                        items.append(s)
            elif raw_list:
                s = _txt(raw_list, max_len=600)
                if _is_usable_bullet(s, min_len=6):
                    items.append(s)
            base[key] = items[:6]
    elif output_type == AdvisingAIOutput.TYPE_RULE_EXPLANATION:
        base["intro"] = _txt(data.get("intro") or "", max_len=4000)
        items_out: list[dict] = []
        for item in data.get("items") or []:
            if not isinstance(item, dict):
                continue
            row = {
                "rule_code": _txt(item.get("rule_code") or "", max_len=128),
                "rule_label": _txt(item.get("rule_label") or "", max_len=400),
                "explanation": _txt(item.get("explanation") or "", max_len=2000),
                "communication_note": _txt(item.get("communication_note") or "", max_len=1200),
            }
            if row["rule_code"] or row["rule_label"]:
                items_out.append(row)
        base["items"] = items_out[:12]
    elif output_type == AdvisingAIOutput.TYPE_TALKING_POINTS:
        tps: list[str] = []
        raw_tps = data.get("talking_points")
        if isinstance(raw_tps, list):
            for item in raw_tps:
                s = _txt(item, max_len=800)
                if _is_usable_bullet(s, min_len=20):
                    tps.append(s)
        elif raw_tps:
            s = _txt(raw_tps, max_len=800)
            if _is_usable_bullet(s, min_len=20):
                tps.append(s)
        base["talking_points"] = tps[:8]
        base["meeting_priority"] = _txt(data.get("meeting_priority") or "Review", max_len=120) or "Review"
    elif output_type == AdvisingAIOutput.TYPE_STUDENT_DRAFT:
        base["student_friendly_explanation"] = _txt(data.get("student_friendly_explanation") or "", max_len=5000)
        base["tone_note"] = _txt(data.get("tone_note") or "Supportive", max_len=120) or "Supportive"
    elif output_type == AdvisingAIOutput.TYPE_PROJECTION_COMMENTARY:
        base["projection_commentary"] = _txt(data.get("projection_commentary") or "", max_len=5000)
        base["load_shape_note"] = _txt(data.get("load_shape_note") or "Review", max_len=120) or "Review"
        cautions: list[str] = []
        for item in data.get("caution_points") or []:
            s = _txt(item, max_len=800)
            if _is_usable_bullet(s, min_len=12):
                cautions.append(s)
        base["caution_points"] = cautions[:8]
    elif output_type == AdvisingAIOutput.TYPE_ACTION_DRAFT:
        base["draft_summary"] = _txt(data.get("draft_summary") or "", max_len=4000)
        base["draft_advisor_remarks"] = _txt(data.get("draft_advisor_remarks") or "", max_len=4000)
        base["draft_follow_up"] = _txt(data.get("draft_follow_up") or "", max_len=4000)
    return base


def _parsed_output_is_substantive(output_type: str, shaped: dict) -> bool:
    if output_type == AdvisingAIOutput.TYPE_STUDENT_INSIGHT:
        summary = (shaped.get("insight_summary") or "").strip()
        if len(summary) < 28:
            return False
        if shaped.get("strengths") or shaped.get("focus_areas") or shaped.get("trend_notes"):
            return True
        return len(summary) >= 120
    if output_type == AdvisingAIOutput.TYPE_RULE_EXPLANATION:
        return bool((shaped.get("intro") or "").strip() or shaped.get("items"))
    if output_type == AdvisingAIOutput.TYPE_TALKING_POINTS:
        return len(shaped.get("talking_points") or []) >= 1
    if output_type == AdvisingAIOutput.TYPE_STUDENT_DRAFT:
        return len((shaped.get("student_friendly_explanation") or "").strip()) >= 36
    if output_type == AdvisingAIOutput.TYPE_PROJECTION_COMMENTARY:
        return bool((shaped.get("projection_commentary") or "").strip())
    if output_type == AdvisingAIOutput.TYPE_ACTION_DRAFT:
        return any(
            len((shaped.get(k) or "").strip()) >= 24
            for k in ("draft_summary", "draft_advisor_remarks", "draft_follow_up")
        )
    return True


def _openai_chat_completion(*, messages: list[dict], purpose: str) -> tuple[dict, str]:
    """Call shared OpenAI client; return (parsed JSON object, model_used)."""
    try:
        data, model_used = call_openai_chat_json(
            messages,
            purpose=purpose,
            model=_advising_ai_model(),
            timeout=_advising_ai_timeout(),
        )
    except PlatformAIError as exc:
        if exc.code == AIErrorCode.AI_RATE_LIMITED:
            raise AdvisingAIRateLimited(exc.user_message) from exc
        raise
    return data, model_used


def _ensure_profile_active_for_ai(student: AdvisingStudentProfile) -> None:
    if not AdvisingStudentProfile.objects.filter(pk=student.pk).exists():
        raise AdvisingAIAborted()
    if is_profile_ai_cancelled(student.pk):
        raise AdvisingAIAborted()


class AdvisingAIContextBuilder:
    def _history_summary(self, transcript_text: str) -> dict:
        _AdvisingContextBuilder, _extract_course_attempts_from_text, _semester_sort_key = _evaluation_resolver_api()
        attempts = _extract_course_attempts_from_text(transcript_text or "")
        grouped = defaultdict(list)
        failed = []
        withdrawn = []
        repeated_counts = defaultdict(int)
        for attempt in attempts:
            grouped[attempt.semester_label or "Unknown semester"].append(attempt)
            repeated_counts[attempt.course_code] += 1
            if attempt.failed:
                failed.append({"course_code": attempt.course_code, "course_title": attempt.course_title, "grade": attempt.grade})
            if attempt.withdrawn:
                withdrawn.append({"course_code": attempt.course_code, "course_title": attempt.course_title})
        semesters = []
        for label in sorted(grouped.keys(), key=_semester_sort_key, reverse=True):
            rows = grouped[label]
            semesters.append(
                {
                    "semester_label": label,
                    "attempt_count": len(rows),
                    "failed_count": sum(1 for row in rows if row.failed),
                    "withdrawn_count": sum(1 for row in rows if row.withdrawn),
                }
            )
        repeated = [
            {"course_code": code, "repeat_count": count}
            for code, count in repeated_counts.items()
            if count > 1
        ]
        return {
            "semesters": semesters[:8],
            "failed_courses": failed[:8],
            "withdrawn_courses": withdrawn[:8],
            "repeated_courses": repeated[:8],
        }

    def build_student_bundle(self, *, student: AdvisingStudentProfile, transcript_text: str, parsed_summary: dict) -> dict:
        _ensure_profile_active_for_ai(student)
        AdvisingContextBuilder, _extract_course_attempts_from_text, _semester_sort_key = _evaluation_resolver_api()
        evaluate_student_profile, get_latest_evaluation_run, is_evaluation_stale = _evaluation_api()
        run = get_latest_evaluation_run(student=student)
        if run is None or is_evaluation_stale(student=student):
            run, _ = evaluate_student_profile(student=student, persist=True)
        context = AdvisingContextBuilder().build(student=student)
        from apps.advising.course_equivalencies import canonicalize_advising_course_code

        def _plan_row_transcript_passed(pc) -> bool:
            att = context.latest_attempt_by_course.get(canonicalize_advising_course_code(pc.entry_code))
            return att is not None and bool(att.passed)

        history_summary = self._history_summary(transcript_text)
        failed_codes = [row["course_code"] for row in history_summary["failed_courses"]]
        course_profiles = [
            profile
            for code in failed_codes
            for profile in [course_advising_profile_service.get_course_profile_by_code(code)]
            if profile
        ][:6]
        recent_actions = [
            {
                "action_type": action.get_action_type_display(),
                "status": action.status,
                "title": action.title,
                "updated_at": action.updated_at.isoformat(),
            }
            for action in student.actions.all().order_by("-updated_at")[:5]
        ]
        max_rules = int(getattr(settings, "ADVISING_AI_MAX_RULE_RESULTS_IN_BUNDLE", 40))
        rule_results = []
        if run:
            items_qs = run.items.all().order_by("rule_code", "id")
            for item in items_qs[:max_rules]:
                rule_results.append(
                    {
                        "rule_code": item.rule_code,
                        "rule_label": item.rule_label,
                        "status": item.status,
                        "short_reason": item.short_reason,
                        "recommendation": item.recommendation,
                        "needs_registrar_review": item.needs_registrar_review,
                    }
                )
        curriculum_summary = {
            "specialization": context.snapshot_data.get("specialization") or student.specialization,
            "current_level": context.current_level_key,
            "next_level": context.next_level_key,
            "curriculum_version": context.curriculum_plan.curriculum_version if context.curriculum_plan else "",
            "outstanding_required_courses": [
                {
                    "course_code": plan_course.entry_code,
                    "course_title": plan_course.entry_title,
                    "requirement_type": plan_course.requirement_type,
                }
                for plan_course in context.curriculum_courses
                if not _plan_row_transcript_passed(plan_course)
            ][:10],
        }
        evaluation_summary = {}
        if run:
            evaluation_summary = {
                "overall_status": run.overall_status,
                "top_issues": list(run.top_issues or [])[:6],
                "top_recommendations": list(run.top_recommendations or [])[:6],
            }
        current_registration = [
            {
                "course_code": row.course_code,
                "course_title": row.course_title,
                "term_label": row.term_label,
            }
            for row in student.current_registrations.all().order_by("course_code")[:16]
        ]
        academic_bundle = {
            "student_basics": {
                "specialization": student.specialization or parsed_summary.get("program") or "",
                "academic_level": student.academic_level or student.level or parsed_summary.get("level") or "",
                "status_code": student.status_code or "",
                "intake_regime": student.intake_regime or "",
                "current_semester_label": student.current_semester_label or "",
            },
            "gpa_indicators": {
                "semester_gpa": str(student.semester_gpa or ""),
                "cumulative_gpa": str(student.cumulative_gpa or ""),
                "level_gpa": str(student.level_gpa or ""),
                "probation_status": student.probation_status or student.probation_label or "",
                "eligibility_status": student.eligibility_status or "",
                "academic_standing": student.academic_standing or "",
                "fdl4_score": str(student.fdl4_score or ""),
                "ielts_score": str(student.ielts_score or ""),
            },
            "history_summary": history_summary,
            "rule_results": rule_results,
            "evaluation_summary": evaluation_summary,
            "current_registration": current_registration,
            "curriculum_summary": curriculum_summary,
            "course_profile_highlights": [
                {
                    "course_code": profile["course_code"],
                    "assessment_mode": profile["assessment_mode_label"],
                    "tags": profile["effective_tag_labels"][:5],
                }
                for profile in course_profiles
            ],
            "action_history_summary": recent_actions,
            "policy_version": run.policy_version.version_number if run and run.policy_version else None,
            "missing_data_notes": [
                note
                for note in [
                    "English evidence is missing." if not (student.fdl4_score or student.ielts_score) else "",
                    "Intake semester is missing." if not student.intake_semester else "",
                ]
                if note
            ],
        }
        artifact_name = ""
        if student.latest_transcript_artifact_id:
            artifact_name = (student.latest_transcript_artifact.original_name or "") if student.latest_transcript_artifact else ""
        return build_deidentified_advising_ai_packet(
            profile_id=student.pk,
            student_id=student.student_id or "",
            student_name=student.student_name or "",
            parsed_summary=parsed_summary,
            academic_bundle=academic_bundle,
            transcript_text=transcript_text,
            artifact_original_name=artifact_name,
        )

    def build_projection_bundle(self, *, projection: StudentProjection) -> dict:
        active_items = list(projection.items.filter(included=True, manually_removed=False).select_related("course"))
        load_summary = course_advising_profile_service.summarize_semester_load([item.course for item in active_items])
        student = projection.student
        ctx = identifier_context_for_profile(
            profile_id=student.pk,
            student_id=student.student_id or "",
            student_name=student.student_name or "",
            parsed_summary=student.transcript_summary_json or {},
        )
        raw = {
            "student_ref": ctx.student_ref,
            "decision_boundaries": (
                "Projection courses are deterministic. Explain load shape only; do not change projected courses."
            ),
            "target_term": projection.run.target_term,
            "projection_status": projection.status,
            "confidence_type": projection.confidence_type,
            "summary_text": projection.summary_text,
            "warning_flags": projection.warning_flags_json or [],
            "projected_courses": [
                {
                    "course_code": item.course.code,
                    "course_title": item.course.title,
                    "source_bucket": item.source_bucket,
                    "reason_code": item.reason_code,
                    "reason_text": item.reason_text,
                    "assessment_tags": (course_advising_profile_service.get_course_profile(item.course_id) or {}).get("effective_tag_labels", []),
                }
                for item in active_items
            ],
            "semester_load_summary": load_summary,
        }
        return redact_outbound_packet(raw, ctx)

    def build_action_bundle(self, *, action: AdvisingAction) -> dict:
        student = action.student
        ctx = identifier_context_for_profile(
            profile_id=student.pk,
            student_id=student.student_id or "",
            student_name=student.student_name or "",
            parsed_summary=student.transcript_summary_json or {},
        )
        raw = {
            "student_ref": ctx.student_ref,
            "decision_boundaries": "Draft editable action wording only. Do not approve or deny the action.",
            "action_type": action.get_action_type_display(),
            "action_status": action.status,
            "title": action.title,
            "summary": action.summary,
            "student_reason": action.student_reason,
            "advisor_remarks": action.advisor_remarks,
            "next_step": action.next_step,
            "urgency": action.urgency,
            "linked_courses": [
                {
                    "course_code": link.course.code,
                    "course_title": link.course.title,
                }
                for link in action.linked_courses.select_related("course")
            ],
            "rule_snapshot": action.rule_snapshot_json or {},
        }
        return redact_outbound_packet(raw, ctx)


def _fingerprint(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _upsert_output(*, filters: dict, output_type: str, status: str, content_json: dict, prompt_version: str, model_name: str, source_fingerprint: str, stale: bool = False, error_message: str = "") -> AdvisingAIOutput:
    obj, _ = AdvisingAIOutput.objects.get_or_create(output_type=output_type, **filters)
    obj.status = status
    obj.content_json = content_json
    obj.prompt_version = prompt_version
    obj.model_name = model_name
    obj.source_fingerprint = source_fingerprint
    obj.stale = stale
    obj.error_message = error_message
    obj.generated_at = timezone.now() if status in {AdvisingAIOutput.STATUS_READY, AdvisingAIOutput.STATUS_NOT_CONFIGURED, AdvisingAIOutput.STATUS_ERROR} else obj.generated_at
    obj.save()
    return obj


def _generate_output_content(
    *,
    output_type: str,
    bundle: dict,
    privacy_ctx: AdvisingIdentifierContext | None = None,
) -> tuple[str, dict, str]:
    """
    Returns (status, content_json, internal_error_message).

    ``internal_error_message`` is for admin storage only — not copied into staff-facing JSON.
    """
    config = get_prompt_config(output_type)
    if not _openai_configured():
        return AdvisingAIOutput.STATUS_NOT_CONFIGURED, dict(config["default"]), ""
    purpose = f"advising_{output_type.lower()}"
    try:
        data, used_model = _openai_chat_completion(
            messages=build_prompt_messages(output_type=output_type, bundle=bundle),
            purpose=purpose,
        )
        if not isinstance(data, dict):
            raise ValueError("Model response was not a JSON object.")
        shaped = _shape_and_sanitize_ai_output(
            output_type=output_type,
            data=data,
            privacy_ctx=privacy_ctx,
        )
        if not _parsed_output_is_substantive(output_type, shaped):
            raise ValueError("Model JSON failed validation or was too thin to use.")
        ready_payload = dict(shaped)
        ready_payload["_model_name"] = used_model
        return AdvisingAIOutput.STATUS_READY, ready_payload, ""
    except AdvisingAIRateLimited:
        raise
    except PlatformAIError as exc:
        if exc.code == AIErrorCode.AI_RATE_LIMITED:
            raise AdvisingAIRateLimited(exc.user_message) from exc
        if output_type == AdvisingAIOutput.TYPE_STUDENT_INSIGHT:
            raise
        return AdvisingAIOutput.STATUS_ERROR, dict(config["default"]), (exc.admin_message or exc.user_message)[:500]
    except Exception as exc:
        return AdvisingAIOutput.STATUS_ERROR, dict(config["default"]), str(exc)[:500]


def _mirror_student_bundle_to_profile(
    profile: AdvisingStudentProfile,
    bundle: dict[str, AdvisingAIOutput],
    *,
    privacy_ctx: AdvisingIdentifierContext | None = None,
):
    insight = bundle.get(AdvisingAIOutput.TYPE_STUDENT_INSIGHT)
    explanations = bundle.get(AdvisingAIOutput.TYPE_RULE_EXPLANATION)
    talking = bundle.get(AdvisingAIOutput.TYPE_TALKING_POINTS)
    draft = bundle.get(AdvisingAIOutput.TYPE_STUDENT_DRAFT)
    insight_json = (insight.content_json if insight else {}) or {}
    explanations_json = (explanations.content_json if explanations else {}) or {}
    talking_json = (talking.content_json if talking else {}) or {}
    draft_json = (draft.content_json if draft else {}) or {}
    merged_strengths: list[str] = []
    if insight_json.get("strength_label"):
        merged_strengths.append(str(insight_json.get("strength_label")))
    merged_strengths.extend(_coerce_list(insight_json.get("strengths")))
    pctx = privacy_ctx
    strengths = [
        s
        for s in (_sanitize_llm_text(x, max_len=600, privacy_ctx=pctx) for x in merged_strengths)
        if _is_usable_bullet(s, min_len=6)
    ][:4]
    merged_focus: list[str] = []
    merged_focus.extend(_coerce_list(insight_json.get("focus_areas")))
    merged_focus.extend(_coerce_list(insight_json.get("weaknesses")))
    focus_areas = [
        s
        for s in (_sanitize_llm_text(x, max_len=600, privacy_ctx=pctx) for x in merged_focus)
        if _is_usable_bullet(s, min_len=6)
    ][:4]
    merged_trends: list[str] = []
    if insight_json.get("trend_label"):
        merged_trends.append(str(insight_json.get("trend_label")))
    merged_trends.extend(_coerce_list(insight_json.get("trend_notes")))
    trend_notes = [
        s
        for s in (_sanitize_llm_text(x, max_len=600, privacy_ctx=pctx) for x in merged_trends)
        if _is_usable_bullet(s, min_len=6)
    ][:4]
    talking_points = _coerce_list(talking_json.get("talking_points"))
    if not talking_points and insight_json.get("actions"):
        talking_points = _coerce_list(insight_json.get("actions"))
    talking_points = [s for s in talking_points if _is_usable_bullet(s, min_len=18)][:6]
    summary_text = _sanitize_llm_text(
        insight_json.get("insight_summary") or insight_json.get("summary") or "AI insight is not available yet.",
        max_len=4000,
        privacy_ctx=pctx,
    )
    meeting_priority = _sanitize_llm_text(
        talking_json.get("meeting_priority") or insight_json.get("attention_label") or "Review",
        max_len=120,
        privacy_ctx=pctx,
    ) or "Review"
    secondary_types = (
        AdvisingAIOutput.TYPE_RULE_EXPLANATION,
        AdvisingAIOutput.TYPE_TALKING_POINTS,
        AdvisingAIOutput.TYPE_STUDENT_DRAFT,
    )
    partial_other_errors = bool(
        insight
        and insight.status == AdvisingAIOutput.STATUS_READY
        and any(
            bundle.get(ot) and bundle[ot].status == AdvisingAIOutput.STATUS_ERROR for ot in secondary_types
        )
    )
    # Primary UX: if the main insight succeeded, treat the profile as READY even if a secondary output failed.
    if insight and insight.status == AdvisingAIOutput.STATUS_READY:
        profile.analysis_status = "READY"
    elif insight and insight.status == AdvisingAIOutput.STATUS_NOT_CONFIGURED:
        profile.analysis_status = "NOT_CONFIGURED"
    elif insight and insight.status == AdvisingAIOutput.STATUS_ERROR:
        profile.analysis_status = "ERROR"
    else:
        statuses = [item.status for item in bundle.values() if item]
        if statuses and all(status == AdvisingAIOutput.STATUS_READY for status in statuses):
            profile.analysis_status = "READY"
        elif any(status == AdvisingAIOutput.STATUS_RUNNING for status in statuses):
            profile.analysis_status = "RUNNING"
        elif any(status == AdvisingAIOutput.STATUS_PENDING for status in statuses):
            profile.analysis_status = "PENDING"
        elif any(status == AdvisingAIOutput.STATUS_NOT_CONFIGURED for status in statuses):
            profile.analysis_status = "NOT_CONFIGURED"
        elif any(status == AdvisingAIOutput.STATUS_ERROR for status in statuses):
            profile.analysis_status = "ERROR"
        else:
            profile.analysis_status = ""

    profile.analysis_model = next((item.model_name for item in bundle.values() if item and item.model_name), "")
    profile.analysis_ran_at = max(
        [item.generated_at for item in bundle.values() if item and item.generated_at],
        default=None,
    )
    profile.analysis_json = {
        "insight_summary": insight_json.get("insight_summary", ""),
        "strengths": strengths,
        "focus_areas": focus_areas,
        "trend_notes": trend_notes,
        "rule_explanations_intro": explanations_json.get("intro", ""),
        "rule_explanations": (explanations_json.get("items") or [])[:6],
        "advisor_talking_points": talking_points,
        "meeting_priority": meeting_priority,
        "student_friendly_explanation": _sanitize_llm_text(
            draft_json.get("student_friendly_explanation") or "",
            max_len=5000,
            privacy_ctx=pctx,
        ),
        "tone_note": _sanitize_llm_text(draft_json.get("tone_note") or "", max_len=120, privacy_ctx=pctx),
        "summary": summary_text,
        "ai_outputs_partial": partial_other_errors,
        # Legacy mirrors kept so existing card/status consumers stay stable while the UI
        # moves to the newer structured advisory outputs.
        "strength_label": strengths[0] if strengths else "Unknown",
        "focus_label": (
            fl
            if (fl := _sanitize_llm_text(insight_json.get("focus_label") or "", max_len=600, privacy_ctx=pctx))
            and _is_usable_bullet(fl, min_len=6)
            else (focus_areas[0] if focus_areas else "General Review")
        ),
        "trend_label": trend_notes[0] if trend_notes else "",
        "attention_label": meeting_priority,
        "weaknesses": focus_areas,
        "actions": talking_points,
    }
    profile.save(update_fields=["analysis_status", "analysis_model", "analysis_ran_at", "analysis_json", "updated_at"])


def generate_student_ai_bundle(
    *,
    student: AdvisingStudentProfile,
    transcript_text: str,
    parsed_summary: dict,
    force: bool = False,
) -> dict[str, AdvisingAIOutput]:
    outputs, _meta = generate_student_ai_bundle_with_meta(
        student=student,
        transcript_text=transcript_text,
        parsed_summary=parsed_summary,
        force=force,
    )
    return outputs


def generate_student_ai_bundle_with_meta(
    *,
    student: AdvisingStudentProfile,
    transcript_text: str,
    parsed_summary: dict,
    force: bool = False,
) -> tuple[dict[str, AdvisingAIOutput], dict]:
    """Run profile AI bundle; return (outputs, job metadata: input_hash, model_used, privacy_summary)."""
    _ensure_profile_active_for_ai(student)
    privacy_ctx = identifier_context_for_profile(
        profile_id=student.pk,
        student_id=student.student_id or "",
        student_name=student.student_name or "",
        parsed_summary=parsed_summary,
    )
    builder = AdvisingAIContextBuilder()
    bundle_payload = builder.build_student_bundle(student=student, transcript_text=transcript_text, parsed_summary=parsed_summary)
    artifact_name = ""
    if student.latest_transcript_artifact_id and student.latest_transcript_artifact:
        artifact_name = student.latest_transcript_artifact.original_name or ""
    privacy_summary = build_advising_ai_privacy_summary(
        ctx=privacy_ctx,
        transcript_text=transcript_text,
        deidentified_packet=bundle_payload,
        artifact_original_name=artifact_name,
        source_student_id=student.student_id or "",
        source_student_name=student.student_name or "",
        source_dob=str(parsed_summary.get("birth_date") or ""),
    )
    source_fingerprint = _fingerprint(bundle_payload)
    filters = {"student": student, "projection": None, "action": None}
    outputs: dict[str, AdvisingAIOutput] = {}
    model_used = ""

    for output_type in [
        AdvisingAIOutput.TYPE_STUDENT_INSIGHT,
        AdvisingAIOutput.TYPE_RULE_EXPLANATION,
        AdvisingAIOutput.TYPE_TALKING_POINTS,
        AdvisingAIOutput.TYPE_STUDENT_DRAFT,
    ]:
        _ensure_profile_active_for_ai(student)
        config = get_prompt_config(output_type)
        existing = AdvisingAIOutput.objects.filter(output_type=output_type, **filters).order_by("-updated_at", "-id").first()
        if existing and existing.source_fingerprint == source_fingerprint and not existing.stale and existing.status in {AdvisingAIOutput.STATUS_READY, AdvisingAIOutput.STATUS_NOT_CONFIGURED} and not force:
            outputs[output_type] = existing
            if existing.model_name and not model_used:
                model_used = existing.model_name
            continue
        if existing and existing.source_fingerprint != source_fingerprint and not existing.stale:
            existing.stale = True
            existing.save(update_fields=["stale", "updated_at"])
        status, content, internal_err = _generate_output_content(
            output_type=output_type,
            bundle=bundle_payload,
            privacy_ctx=privacy_ctx,
        )
        model_name = content.pop("_model_name", "") if isinstance(content, dict) else ""
        if model_name:
            model_used = model_name
        outputs[output_type] = _upsert_output(
            filters=filters,
            output_type=output_type,
            status=status,
            content_json=content,
            prompt_version=config["version"],
            model_name=model_name,
            source_fingerprint=source_fingerprint,
            stale=False,
            error_message=internal_err,
        )

    _mirror_student_bundle_to_profile(student, outputs, privacy_ctx=privacy_ctx)
    student.refresh_from_db()
    if not model_used:
        model_used = student.analysis_model or _advising_ai_model()
    return outputs, {
        "input_hash": source_fingerprint,
        "model_used": model_used,
        "privacy_summary": privacy_summary,
    }


def generate_projection_commentary(*, projection: StudentProjection, force: bool = False) -> AdvisingAIOutput:
    bundle = AdvisingAIContextBuilder().build_projection_bundle(projection=projection)
    source_fingerprint = _fingerprint(bundle)
    filters = {"student": projection.student, "projection": projection, "action": None}
    output_type = AdvisingAIOutput.TYPE_PROJECTION_COMMENTARY
    config = get_prompt_config(output_type)
    existing = AdvisingAIOutput.objects.filter(output_type=output_type, **filters).order_by("-updated_at", "-id").first()
    if existing and existing.source_fingerprint == source_fingerprint and not existing.stale and existing.status in {AdvisingAIOutput.STATUS_READY, AdvisingAIOutput.STATUS_NOT_CONFIGURED} and not force:
        return existing
    if existing and existing.source_fingerprint != source_fingerprint and not existing.stale:
        existing.stale = True
        existing.save(update_fields=["stale", "updated_at"])
    student = projection.student
    privacy_ctx = identifier_context_for_profile(
        profile_id=student.pk,
        student_id=student.student_id or "",
        student_name=student.student_name or "",
        parsed_summary=student.transcript_summary_json or {},
    )
    status, content, internal_err = _generate_output_content(
        output_type=output_type,
        bundle=bundle,
        privacy_ctx=privacy_ctx,
    )
    model_name = content.pop("_model_name", "") if isinstance(content, dict) else ""
    return _upsert_output(
        filters=filters,
        output_type=output_type,
        status=status,
        content_json=content,
        prompt_version=config["version"],
        model_name=model_name,
        source_fingerprint=source_fingerprint,
        stale=False,
        error_message=internal_err,
    )


def generate_action_draft(*, action: AdvisingAction, force: bool = False) -> AdvisingAIOutput:
    bundle = AdvisingAIContextBuilder().build_action_bundle(action=action)
    source_fingerprint = _fingerprint(bundle)
    filters = {"student": action.student, "projection": None, "action": action}
    output_type = AdvisingAIOutput.TYPE_ACTION_DRAFT
    config = get_prompt_config(output_type)
    existing = AdvisingAIOutput.objects.filter(output_type=output_type, **filters).order_by("-updated_at", "-id").first()
    if existing and existing.source_fingerprint == source_fingerprint and not existing.stale and existing.status in {AdvisingAIOutput.STATUS_READY, AdvisingAIOutput.STATUS_NOT_CONFIGURED} and not force:
        return existing
    if existing and existing.source_fingerprint != source_fingerprint and not existing.stale:
        existing.stale = True
        existing.save(update_fields=["stale", "updated_at"])
    student = action.student
    privacy_ctx = identifier_context_for_profile(
        profile_id=student.pk,
        student_id=student.student_id or "",
        student_name=student.student_name or "",
        parsed_summary=student.transcript_summary_json or {},
    )
    status, content, internal_err = _generate_output_content(
        output_type=output_type,
        bundle=bundle,
        privacy_ctx=privacy_ctx,
    )
    model_name = content.pop("_model_name", "") if isinstance(content, dict) else ""
    return _upsert_output(
        filters=filters,
        output_type=output_type,
        status=status,
        content_json=content,
        prompt_version=config["version"],
        model_name=model_name,
        source_fingerprint=source_fingerprint,
        stale=False,
        error_message=internal_err,
    )


def mark_student_ai_outputs_stale(*, student: AdvisingStudentProfile):
    AdvisingAIOutput.objects.filter(student=student, output_type__in=[
        AdvisingAIOutput.TYPE_STUDENT_INSIGHT,
        AdvisingAIOutput.TYPE_RULE_EXPLANATION,
        AdvisingAIOutput.TYPE_TALKING_POINTS,
        AdvisingAIOutput.TYPE_STUDENT_DRAFT,
    ]).update(stale=True, updated_at=timezone.now())
    student.analysis_status = "STALE"
    student.save(update_fields=["analysis_status", "updated_at"])
