"""The Observatory — restricted UI (Phase 1B / 2E)."""

from __future__ import annotations

import html
import json
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_http_methods

from apps.catalog.leadership_course_scope import LeadershipScopeType
from apps.observatory.models import ObservatoryAnalysisRun
from apps.observatory.services.leadership_explainer import (
    build_pillar_leadership_explanations,
    explain_leadership_snapshot,
)
from apps.observatory.services.teaching_learning_portfolio import (
    build_teaching_learning_portfolio,
)
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.observatory.services.persistence import canonical_json_hash, create_observatory_analysis_run
from apps.observatory.services.scope_constellation import (
    build_observatory_scope_constellation,
    merged_scope_params_from_request,
    observatory_overview_allowed,
    observatory_safe_post_redirect_query,
    observatory_scope_hidden_fields,
    observatory_scope_query_for_poll,
    parent_leadership_scope_for_observatory_ui,
)
from apps.observatory.services.scan_ui import (
    ACTIVE_OBSERVATORY_RUN_STATUSES,
    OBSERVATORY_SCOPE_SCAN_DAILY_LIMIT_MESSAGE,
    latest_observatory_run_for_scope,
    observatory_ai_brief_bulk_child_scan_targets,
    observatory_ai_brief_status_for_scope,
    observatory_openai_configured,
    observatory_plan_bulk_ai_brief_child_queue,
    observatory_scan_active_for_this_scope,
    observatory_scope_has_scan_created_today,
    observatory_scope_scan_daily_limit_applies,
    observatory_scope_scan_daily_limit_status,
    observatory_show_other_scope_completed_brief_superuser_note,
    observatory_user_may_start_scope_scan,
    observatory_user_may_use_coverage_manager,
    pillar_label_by_key,
)
from apps.observatory.tasks import run_observatory_analysis_pipeline
from apps.workflows.models import AuditLog

# POST body discriminator (Phase AI-6G): never trust client for scope selection — only for routing.
OBSERVATORY_OVERVIEW_POST_ACTION_SCAN_ACTIVE_SCOPE = "scan_active_scope"
OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS = "bulk_queue_visible_child_ai_briefs"


def _observatory_bulk_scan_limit() -> int:
    try:
        return max(1, int(getattr(settings, "OBSERVATORY_BULK_SCAN_LIMIT", 10)))
    except (TypeError, ValueError):
        return 10


def _observatory_bulk_scan_audit_entity_id(active_scope) -> str:
    """Stable AuditLog.entity_id for bulk Observatory actions (<= 64 chars — AuditLog field limit)."""
    st = str(getattr(active_scope.scope_type, "value", None) or active_scope.scope_type or "").strip()
    lab = str(active_scope.display_label or "").strip()
    raw = f"{st}:{lab}" if lab else st
    return raw[:64]


def _fmt_pct(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{100.0 * float(value):.1f}%"


# Short labels for the Phase 3A hero orbit preview (distinct from full pillar titles).
_ORBIT_ABBR: dict[str, str] = {
    "teaching_learning": "T&L",
    "research_knowledge": "R&K",
    "industry_employability": "Ind.",
    "innovation_entrepreneurship": "I&E",
    "recognition_visibility": "Rec.",
}

_PLANET_STATUS_CLASS: dict[str, str] = {
    "measured": "observatory-planet--measured",
    "partial": "observatory-planet--partial",
    "weakly_instrumented": "observatory-planet--weak",
    "future_required": "observatory-planet--future",
    "not_instrumented": "observatory-planet--not-instrumented",
}

# Phase 3D / 3F — maturity halo around hero planets (CSS-only; equatorial "ring" uses .observatory-planet-ring).
_PLANET_HALO_CLASS: dict[str, str] = {
    "measured": "observatory-planet-halo observatory-planet-halo--measured",
    "partial": "observatory-planet-halo observatory-planet-halo--partial",
    "weakly_instrumented": "observatory-planet-halo observatory-planet-halo--weak",
    "future_required": "observatory-planet-halo observatory-planet-halo--future",
    "not_instrumented": "observatory-planet-halo observatory-planet-halo--not-instrumented",
}


def _planet_modifier_class(status: str) -> str:
    return _PLANET_STATUS_CLASS.get(status, "observatory-planet--partial")


def _planet_score_intensity(score: float | None) -> float:
    """0.2–1.0 for CSS --planet-score-intensity when score is a 0–1 ratio; muted when None."""
    if score is None:
        return 0.28
    try:
        s = max(0.0, min(1.0, float(score)))
    except (TypeError, ValueError):
        return 0.28
    return round(0.22 + 0.78 * s, 3)


def _planet_coverage_intensity(evidence_coverage: float | None) -> float:
    """0–1 for CSS --planet-coverage-intensity (pillar evidence_coverage ratio)."""
    if evidence_coverage is None:
        return 0.35
    try:
        return round(max(0.0, min(1.0, float(evidence_coverage))), 3)
    except (TypeError, ValueError):
        return 0.35


def _planet_confidence_intensity(confidence: str | None) -> float:
    """0–1 for CSS --planet-confidence-intensity from calibrated pillar confidence label."""
    c = (confidence or "low").strip().lower()
    if c == "high":
        return 1.0
    if c in ("medium", "moderate", "med"):
        return 0.58
    return 0.28


def _planet_halo_class(status: str) -> str:
    return _PLANET_HALO_CLASS.get(status, "observatory-planet-halo observatory-planet-halo--partial")


def _dwarf_score_ratio(overall_score: float | None) -> float | None:
    """Return 0–1 headline score ratio, or None when no headline score (presentation only)."""
    if overall_score is None:
        return None
    try:
        return max(0.0, min(1.0, float(overall_score)))
    except (TypeError, ValueError):
        return None


def _dwarf_state_class(overall_score: float | None) -> str:
    """CSS class for red dwarf evolution (Phase 3E); does not alter scoring."""
    r = _dwarf_score_ratio(overall_score)
    if r is None:
        return "observatory-dwarf-state--unknown"
    if r < 0.2:
        return "observatory-dwarf-state--dim"
    if r < 0.4:
        return "observatory-dwarf-state--stable"
    if r < 0.6:
        return "observatory-dwarf-state--active"
    if r < 0.8:
        return "observatory-dwarf-state--high-energy"
    return "observatory-dwarf-state--red-giant-horizon"


def _dwarf_state_label(overall_score: float | None) -> str:
    r = _dwarf_score_ratio(overall_score)
    if r is None:
        return "Insufficient evidence"
    if r < 0.2:
        return "Dim red dwarf"
    if r < 0.4:
        return "Stable red dwarf"
    if r < 0.6:
        return "Active red dwarf"
    if r < 0.8:
        return "High-energy red dwarf"
    return "Red-giant horizon"


def _dwarf_state_description(overall_score: float | None) -> str:
    r = _dwarf_score_ratio(overall_score)
    if r is None:
        return (
            "Headline score is not available until enough pillars carry instrumented, "
            "confident evidence for this scope."
        )
    if r < 0.2:
        return "Early aggregate signal—prioritise evidence depth and denominator health."
    if r < 0.4:
        return "Foundational performance evidence is present; strengthen coverage and confidence."
    if r < 0.6:
        return "Several pillars are contributing measurable evidence to the headline score."
    if r < 0.8:
        return "Strong cross-pillar signal with improving evidence breadth."
    return "Mature headline posture for this snapshot—still validate thin pillars in the evidence layer."


def _pillar_orbit_preview(pillar_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Five-node hero preview: abbreviation + score or Not measured (display-only)."""
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(pillar_rows):
        p = row["pillar"]
        abbr = _ORBIT_ABBR.get(p.key, p.label[:10])
        if p.score is not None and row.get("score_pct"):
            score_display = row["score_pct"]
        else:
            score_display = "Not measured"
        cov = row.get("coverage_pct") or "—"
        conf = (p.confidence or "low").replace("_", " ").title()
        lim_n = len(p.limitations) if p.limitations else 0
        detail = (
            f"{p.label} · Status: {p.status} · Score: {score_display} · "
            f"Evidence coverage: {cov} · Confidence: {conf} · Limitation notes: {lim_n}"
        )
        out.append(
            {
                "abbr": abbr,
                "score_display": score_display,
                "pillar_key": p.key,
                "full_label": p.label,
                "status": p.status,
                "planet_class": f"observatory-planet {_planet_modifier_class(p.status)}",
                "halo_class": _planet_halo_class(p.status),
                "orbit_start_deg": -90 + idx * 72,
                "orbit_duration_sec": 108 + (idx * 11) % 37,
                "score_intensity": _planet_score_intensity(p.score),
                "coverage_intensity": _planet_coverage_intensity(p.evidence_coverage),
                "confidence_intensity": _planet_confidence_intensity(p.confidence),
                "coverage_pct": cov,
                "confidence_title": conf,
                "limitations_count": lim_n,
                "detail_title": detail,
                "aria_detail": detail,
            }
        )
    return out


def _pillar_ai_insight_flags(latest_run: ObservatoryAnalysisRun | None, completed: bool) -> dict[str, bool]:
    if not completed or latest_run is None:
        return {}
    out: dict[str, bool] = {}
    for pa in latest_run.pillar_analyses.all():
        out[pa.pillar_key] = pa.status == "COMPLETED" and bool(pa.output_json)
    return out


def _ai_payload_has_signal(body: Any) -> bool:
    """True when stored pillar AI JSON has at least one substantive display field."""
    if not isinstance(body, dict) or not body:
        return False
    for k in (
        "executive_summary",
        "risk_level",
        "strengths",
        "weak_areas",
        "recommended_actions",
        "bottlenecks",
        "evidence_gaps",
    ):
        v = body.get(k)
        if isinstance(v, str) and v.strip():
            return True
        if isinstance(v, (list, tuple)) and len(v) > 0:
            return True
    return False


def _pillar_overlay_rows(
    pillar_rows: list[dict[str, Any]],
    latest_run: ObservatoryAnalysisRun | None,
    show_completed_ai: bool,
    *,
    snapshot,
) -> list[dict[str, Any]]:
    """Measurement + AI snapshot per pillar for the hero intelligence overlay (display-only)."""
    ai_by: dict[str, dict[str, Any]] = {}
    if show_completed_ai and latest_run is not None:
        for pa in latest_run.pillar_analyses.all():
            raw = pa.output_json
            ai_by[pa.pillar_key] = raw if isinstance(raw, dict) else {}

    pillar_leadership = build_pillar_leadership_explanations(snapshot)

    out: list[dict[str, Any]] = []
    for row in pillar_rows:
        p = row["pillar"]
        body = ai_by.get(p.key, {})
        lims = list(p.limitations or ())[:8]
        out.append(
            {
                "pillar": p,
                "pillar_key": p.key,
                "score_pct": row.get("score_pct"),
                "coverage_pct": row.get("coverage_pct"),
                "limitations_preview": lims,
                "ai_body": body,
                "ai_has_content": bool(show_completed_ai and _ai_payload_has_signal(body)),
                "leadership": pillar_leadership.get(p.key),
            }
        )
    return out


def _snapshot_json_pre(snapshot) -> str:
    raw = json.dumps(snapshot.to_jsonable(), indent=2, default=str)
    return mark_safe(f'<pre class="observatory-json-pre">{html.escape(raw)}</pre>')


def _constellation_mini_display_rows(
    minis,
    *,
    prefetched_ai_runs: list,
    stale_days: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for mini in minis:
        s = build_observatory_snapshot(mini.scope)
        live_mini_hash = canonical_json_hash(s.to_jsonable())
        st_ai = observatory_ai_brief_status_for_scope(
            mini.scope,
            live_measurement_input_hash=live_mini_hash,
            prefetched_runs=prefetched_ai_runs,
            stale_days=stale_days,
        )
        rows.append(
            {
                "href": f"{reverse('observatory:overview')}?{mini.nav_query}",
                "label": mini.display_name,
                "short": mini.short_label,
                "score_pct": _fmt_pct(s.overall_score) or "—",
                "dwarf_class": _dwarf_state_class(s.overall_score),
                "active": mini.is_active,
                "is_active_scope": mini.is_active,
                "scope_type": str(mini.scope.scope_type),
                "ai_brief_label": st_ai.label,
                "ai_brief_css": st_ai.css_modifier,
                "ai_brief_message": st_ai.message,
                "ai_brief_generated_at": st_ai.completed_at or st_ai.created_at,
            }
        )
    return rows


def _overview_context(
    request,
    snapshot,
    *,
    constellation,
) -> dict[str, Any]:
    merged_scope_params = merged_scope_params_from_request(request)
    metrics_flat: list[dict[str, Any]] = []
    for pillar in snapshot.pillars:
        for m in pillar.metrics:
            metrics_flat.append(
                {
                    "pillar_label": pillar.label,
                    "metric": m,
                    "score_pct": _fmt_pct(m.score),
                    "coverage_pct": _fmt_pct(m.evidence_coverage),
                }
            )

    poll_q = observatory_scope_query_for_poll(merged_scope_params)
    poll_url = reverse("observatory:scan_status")
    if poll_q:
        poll_url = f"{poll_url}?{poll_q}"

    active_scope = constellation.active_scope
    live_measurement_input_hash = canonical_json_hash(snapshot.to_jsonable())
    prefetched_ai_runs = list(
        ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
    )
    stale_days = int(getattr(settings, "OBSERVATORY_AI_BRIEF_STALE_DAYS", 7))
    constellation_mini_rows = _constellation_mini_display_rows(
        constellation.minis,
        prefetched_ai_runs=prefetched_ai_runs,
        stale_days=stale_days,
    )
    observatory_ai_brief_status = observatory_ai_brief_status_for_scope(
        active_scope,
        live_measurement_input_hash=live_measurement_input_hash,
        prefetched_runs=prefetched_ai_runs,
        stale_days=stale_days,
    ).for_template()

    observatory_parent_ai_brief_status = None
    parent_scope_ui = parent_leadership_scope_for_observatory_ui(
        constellation.home_scope,
        active_scope,
    )
    if parent_scope_ui is not None and parent_scope_ui.scope_type != LeadershipScopeType.NONE:
        ps_snapshot = build_observatory_snapshot(parent_scope_ui)
        observatory_parent_ai_brief_status = observatory_ai_brief_status_for_scope(
            parent_scope_ui,
            live_measurement_input_hash=canonical_json_hash(ps_snapshot.to_jsonable()),
            prefetched_runs=prefetched_ai_runs,
            stale_days=stale_days,
        ).for_template()

    scan_active_global = ObservatoryAnalysisRun.objects.filter(
        status__in=ACTIVE_OBSERVATORY_RUN_STATUSES
    ).exists()
    scan_active_this_scope = observatory_scan_active_for_this_scope(
        active_scope,
        live_measurement_input_hash=live_measurement_input_hash,
    )
    latest_run = latest_observatory_run_for_scope(
        active_scope,
        live_measurement_input_hash=live_measurement_input_hash,
    )
    latest_run_is_active = bool(
        latest_run is not None and latest_run.status in ACTIVE_OBSERVATORY_RUN_STATUSES
    )
    show_latest_scan_completed_ai = bool(latest_run is not None and latest_run.status == "COMPLETED")
    show_latest_scan_failed_panel = bool(
        latest_run is not None and latest_run.status in ("FAILED", "PARTIAL")
    )
    pillar_ai_insight = _pillar_ai_insight_flags(latest_run, show_latest_scan_completed_ai)
    pillar_ai_insight_keys = frozenset(k for k, v in pillar_ai_insight.items() if v)

    pillar_rows = [
        {
            "pillar": p,
            "score_pct": _fmt_pct(p.score),
            "coverage_pct": _fmt_pct(p.evidence_coverage),
        }
        for p in snapshot.pillars
    ]

    dwarf_state_class = _dwarf_state_class(snapshot.overall_score)

    observatory_show_scope_intel_empty = bool(
        active_scope.scope_type != LeadershipScopeType.NONE and latest_run is None
    )
    observatory_show_snapshot_json = bool(getattr(request.user, "is_superuser", False))
    visible_child_scope_count = len(constellation_mini_rows)
    observatory_show_scan_controls = observatory_user_may_start_scope_scan(request.user)
    observatory_show_ai_brief_coverage_manager = (
        observatory_user_may_use_coverage_manager(request.user) and visible_child_scope_count > 0
    )
    observatory_scan_daily_limit = observatory_scope_scan_daily_limit_status(
        request.user,
        active_scope,
        live_measurement_input_hash=live_measurement_input_hash,
        prefetched_runs=prefetched_ai_runs,
    ).for_template()
    observatory_scan_controls_leadership = bool(
        observatory_show_scan_controls
        and observatory_scope_scan_daily_limit_applies(request.user)
    )
    observatory_coverage_manager_leadership = bool(
        observatory_show_ai_brief_coverage_manager
        and not getattr(request.user, "is_superuser", False)
    )
    observatory_bulk_scan_limit = _observatory_bulk_scan_limit()
    observatory_ai_brief_bulk_coverage: dict[str, Any] = {}
    if observatory_show_ai_brief_coverage_manager:
        _, _bulk_dash = observatory_ai_brief_bulk_child_scan_targets(
            constellation.minis,
            prefetched_runs=prefetched_ai_runs,
            stale_days=stale_days,
        )
        observatory_ai_brief_bulk_coverage = _bulk_dash.for_template()
    observatory_other_scope_completed_brief_note = observatory_show_other_scope_completed_brief_superuser_note(
        active_scope,
        live_measurement_input_hash=live_measurement_input_hash,
        matched_run_is_none=(latest_run is None),
        requesting_user_is_superuser=observatory_show_snapshot_json,
    )

    return {
        "snapshot": snapshot,
        "overall_score_pct": _fmt_pct(snapshot.overall_score),
        "overall_coverage_pct": _fmt_pct(snapshot.overall_evidence_coverage),
        "dwarf_state_class": dwarf_state_class,
        "dwarf_state_label": _dwarf_state_label(snapshot.overall_score),
        "dwarf_state_description": _dwarf_state_description(snapshot.overall_score),
        "pillar_rows": pillar_rows,
        "pillar_orbit_preview": _pillar_orbit_preview(pillar_rows),
        "pillar_ai_insight": pillar_ai_insight,
        "pillar_ai_insight_keys": pillar_ai_insight_keys,
        "pillar_overlay_rows": _pillar_overlay_rows(
            pillar_rows,
            latest_run,
            show_latest_scan_completed_ai,
            snapshot=snapshot,
        ),
        "metrics_flat": metrics_flat,
        "snapshot_json_pre": _snapshot_json_pre(snapshot) if observatory_show_snapshot_json else "",
        "observatory_show_snapshot_json": observatory_show_snapshot_json,
        "observatory_openai_ready": observatory_openai_configured(),
        "observatory_scan_active_globally": scan_active_global,
        "observatory_scan_active_for_this_scope": scan_active_this_scope,
        "observatory_latest_run_is_active": latest_run_is_active,
        "observatory_intel_scope_label": active_scope.display_label,
        "observatory_show_scope_intel_empty": observatory_show_scope_intel_empty,
        "observatory_other_scope_completed_brief_note": observatory_other_scope_completed_brief_note,
        "latest_run": latest_run,
        "show_latest_scan_completed_ai": show_latest_scan_completed_ai,
        "show_latest_scan_failed_panel": show_latest_scan_failed_panel,
        "pillar_label_map": pillar_label_by_key(),
        "scope_constellation": constellation,
        "scope_constellation_minis": constellation_mini_rows,
        "observatory_scan_poll_url": poll_url,
        "observatory_scope_hidden_fields": observatory_scope_hidden_fields(merged_scope_params),
        "observatory_scope_query_string": poll_q,
        "observatory_show_scan_controls": observatory_show_scan_controls,
        "observatory_scan_controls_leadership": observatory_scan_controls_leadership,
        "observatory_scan_daily_limit": observatory_scan_daily_limit,
        "observatory_scan_daily_limit_exhausted": observatory_scan_daily_limit["exhausted"],
        "observatory_scan_daily_limit_message": observatory_scan_daily_limit["message"],
        "observatory_show_ai_brief_coverage_manager": observatory_show_ai_brief_coverage_manager,
        "observatory_coverage_manager_leadership": observatory_coverage_manager_leadership,
        "observatory_ai_brief_visible_scope_rows": (
            constellation_mini_rows if observatory_show_ai_brief_coverage_manager else []
        ),
        "observatory_bulk_scan_limit": observatory_bulk_scan_limit,
        "observatory_ai_brief_bulk_coverage": observatory_ai_brief_bulk_coverage,
        "observatory_post_action_scan_active": OBSERVATORY_OVERVIEW_POST_ACTION_SCAN_ACTIVE_SCOPE,
        "observatory_post_action_bulk_visible_briefs": OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS,
        "leadership_explanation": explain_leadership_snapshot(snapshot),
        "teaching_learning_portfolio": build_teaching_learning_portfolio(snapshot),
        "observatory_ai_brief_status": observatory_ai_brief_status,
        "observatory_parent_ai_brief_status": observatory_parent_ai_brief_status,
    }


@login_required
@require_http_methods(["GET", "POST"])
def observatory_overview(request):
    """
    Observatory: live measurement snapshot, scope constellation, scan controls (superuser + scoped leadership).
    """
    if not observatory_overview_allowed(request.user):
        return HttpResponseForbidden(
            "The Observatory is restricted to superusers and designated leadership roles."
        )

    scope_params = merged_scope_params_from_request(request)
    constellation = build_observatory_scope_constellation(
        request.user,
        scope_params,
        emit_scope_redirect=(request.method == "GET"),
    )
    if request.method == "GET" and constellation.scope_get_redirect:
        messages.info(
            request,
            constellation.scope_reset_notice
            or "Scope selection reset to your allowed Observatory view.",
        )
        return redirect(constellation.scope_get_redirect)

    scope = constellation.active_scope
    snapshot = build_observatory_snapshot(scope)

    if request.method == "POST":
        post_action = (
            request.POST.get("observatory_post_action") or OBSERVATORY_OVERVIEW_POST_ACTION_SCAN_ACTIVE_SCOPE
        ).strip()

        if post_action == OBSERVATORY_OVERVIEW_POST_ACTION_BULK_VISIBLE_CHILD_BRIEFS:
            if not observatory_user_may_use_coverage_manager(request.user):
                return HttpResponseForbidden(
                    "The AI brief coverage manager is not available for your role."
                )

            bulk_audit_scope = constellation.active_scope
            bulk_eid = _observatory_bulk_scan_audit_entity_id(bulk_audit_scope)
            ast_label = str(bulk_audit_scope.display_label or "")
            ast_type = str(bulk_audit_scope.scope_type or "")

            if not observatory_openai_configured():
                AuditLog.objects.create(
                    actor=request.user,
                    action="OBSERVATORY_BULK_SCAN_BLOCKED",
                    entity_type="ObservatoryBulkScan",
                    entity_id=bulk_eid,
                    after={
                        "active_scope_type": ast_type,
                        "active_scope_label": ast_label,
                        "reason": "openai_key_missing",
                        "skipped_duplicate_active_count": 0,
                        "triggered_by_user_id": request.user.pk,
                    },
                )
                messages.error(
                    request,
                    "OpenAI API key is not configured for Observatory scans.",
                )
                return _redirect_observatory_overview(request)

            bulk_constellation = build_observatory_scope_constellation(
                request.user,
                scope_params,
                emit_scope_redirect=False,
            )
            prefetched_ai_runs = list(
                ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
            )
            stale_days = int(getattr(settings, "OBSERVATORY_AI_BRIEF_STALE_DAYS", 7))
            bulk_limit = _observatory_bulk_scan_limit()
            plan = observatory_plan_bulk_ai_brief_child_queue(
                bulk_constellation.minis,
                prefetched_runs=prefetched_ai_runs,
                stale_days=stale_days,
                bulk_limit=bulk_limit,
                apply_daily_scan_limit=observatory_scope_scan_daily_limit_applies(request.user),
            )
            to_queue = plan.scopes_to_queue
            queued_scope_labels: list[str] = []
            queued_run_ids: list[int] = []
            for child_scope in to_queue:
                run = create_observatory_analysis_run(request.user, child_scope)
                queued_run_ids.append(run.pk)
                queued_scope_labels.append(str(child_scope.display_label or ""))
                run_observatory_analysis_pipeline.delay(run.pk)

            nq = len(to_queue)
            bulk_active = bulk_constellation.active_scope
            ast_type_resolved = str(bulk_active.scope_type or "")
            ast_label_resolved = str(bulk_active.display_label or "")
            eid_resolved = _observatory_bulk_scan_audit_entity_id(bulk_active)

            payload: dict[str, Any] = {
                "active_scope_type": ast_type_resolved,
                "active_scope_label": ast_label_resolved,
                "visible_child_count": plan.visible_child_count,
                "eligible_count": plan.eligible_count,
                "queued_count": nq,
                "skipped_ready_count": plan.skipped_ready_count,
                "skipped_running_count": plan.skipped_running_count,
                "skipped_duplicate_active_count": plan.skipped_duplicate_active_count,
                "skipped_daily_limit_count": plan.skipped_daily_limit_count,
                "skipped_limit_count": plan.skipped_limit_count,
                "bulk_scan_limit": bulk_limit,
                "queued_scope_labels": queued_scope_labels,
                "queued_run_ids": queued_run_ids,
                "triggered_by_user_id": request.user.pk,
            }
            if nq:
                AuditLog.objects.create(
                    actor=request.user,
                    action="OBSERVATORY_BULK_SCAN_QUEUED",
                    entity_type="ObservatoryBulkScan",
                    entity_id=eid_resolved,
                    after=payload,
                )
                messages.success(
                    request,
                    f"Queued {nq} Observatory AI brief scans.",
                )
            else:
                payload["eligible_count"] = 0
                payload["reason"] = "no_visible_scopes_need_ai_brief"
                AuditLog.objects.create(
                    actor=request.user,
                    action="OBSERVATORY_BULK_SCAN_NOOP",
                    entity_type="ObservatoryBulkScan",
                    entity_id=eid_resolved,
                    after=payload,
                )
                messages.info(
                    request,
                    "No visible scopes need a new AI brief.",
                )
            return _redirect_observatory_overview(request)

        if not observatory_user_may_start_scope_scan(request.user):
            return HttpResponseForbidden("Starting Observatory scans is not permitted for your role.")

        if not observatory_openai_configured():
            messages.error(
                request,
                "OpenAI API key is not configured for Observatory scans.",
            )
            return _redirect_observatory_overview(request)

        live_hash = canonical_json_hash(snapshot.to_jsonable())
        if observatory_scan_active_for_this_scope(scope, live_measurement_input_hash=live_hash):
            messages.warning(
                request,
                "An Observatory scan is already in progress for this selected scope.",
            )
            return _redirect_observatory_overview(request)

        if observatory_scope_scan_daily_limit_applies(request.user):
            prefetched_ai_runs = list(
                ObservatoryAnalysisRun.objects.select_related("snapshot").order_by("-created_at")[:260]
            )
            if observatory_scope_has_scan_created_today(
                scope,
                live_measurement_input_hash=live_hash,
                prefetched_runs=prefetched_ai_runs,
            ):
                messages.info(request, OBSERVATORY_SCOPE_SCAN_DAILY_LIMIT_MESSAGE)
                return _redirect_observatory_overview(request)

        run = create_observatory_analysis_run(request.user, scope)
        run_observatory_analysis_pipeline.delay(run.pk)
        messages.success(
            request,
            "Observatory scan started. This page updates automatically while the pipeline runs.",
        )
        return _redirect_observatory_overview(request)

    ctx = _overview_context(
        request,
        snapshot,
        constellation=constellation,
    )
    return render(request, "observatory/overview.html", ctx)


def _redirect_observatory_overview(request):
    merged = merged_scope_params_from_request(request)
    q = observatory_safe_post_redirect_query(request.user, merged)
    if q:
        return redirect(f"{reverse('observatory:overview')}?{q}")
    return redirect("observatory:overview")


@login_required
@require_http_methods(["GET"])
def observatory_scan_status(request):
    """
    HTML fragment for live scan status (GET-only; never creates runs).
    """
    if not observatory_overview_allowed(request.user):
        return HttpResponseForbidden(
            "The Observatory is restricted to superusers and designated leadership roles."
        )
    constellation = build_observatory_scope_constellation(
        request.user,
        request.GET,
        emit_scope_redirect=False,
    )
    scope = constellation.active_scope
    snapshot = build_observatory_snapshot(scope)
    ctx = _overview_context(
        request,
        snapshot,
        constellation=constellation,
    )
    return render(request, "observatory/partials/live_scan_region.html", ctx)
