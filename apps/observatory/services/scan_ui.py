"""
Observatory scan UI helpers (Phase 2E / Phase 6A / Phase AI-6E).

Active-run guard and OpenAI preflight — no Celery enqueue from this module.

Phase AI-6E: persisted AI briefs shown from ``ObservatoryAnalysisRun`` are **scope-matched**:
matching ``snapshot.scope_type``, exact materialized cohort (``snapshot_materialized_course_ids``
on frozen snapshots), or a conservative legacy hash+label fallback when IDs are absent.
Phase AI-6F: deterministic **coverage / freshness** indicators for persisted AI briefs (display only;
no Celery enqueue, no OpenAI, no staleness-triggered scans). Uses **AI-6E** cohort matching rules.
Phase AI-6G: superuser-only **bulk AI brief queue** planning helpers for visible constellation children
(capped by ``OBSERVATORY_BULK_SCAN_LIMIT``); HTTP handlers enqueue existing Observatory Celery tasks only.
Phase AI-6H: ``ObservatoryBulkAiBriefQueuePlan`` exposes skip/eligible counts for aggregate ``AuditLog`` rows on bulk POST (no scan pipeline changes).
Phase AI-6H.1: ``skipped_duplicate_active_count`` separates active cohort duplicate skips from ready/running/limit buckets.
Phase AI-6I: superuser **AI brief coverage manager** adds a read-only **visible child** status grid from the same constellation mini row prep (no new queries per row; no pipeline changes).
Phase AI-8F: scoped leadership (PC / HoU / HoD / AVC) single-scope scan + daily per-cohort limit; HoU / HoD / AVC coverage manager (superuser / VC unchanged).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone as dt_tz
from typing import Any

from django.conf import settings
from django.utils import timezone
from django.utils.formats import date_format

from django.contrib.auth.models import AbstractBaseUser

from apps.accounts.role_resolution import user_effective_role_in
from apps.catalog.leadership_course_scope import LeadershipCourseScope, LeadershipScopeType
from apps.observatory.models import ObservatoryAnalysisRun, ObservatoryMetricSnapshot
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.observatory.services.persistence import canonical_json_hash
from apps.observatory.services.registry import PILLARS
from apps.observatory.services.scope_constellation import ObservatoryConstellationMini

# Run is "in flight" until terminal: COMPLETED, FAILED, or PARTIAL (partial allows a new scan).
OBSERVATORY_LEADERSHIP_SCAN_ROLES: frozenset[str] = frozenset(
    {"PROGRAM_COORDINATOR", "HOU", "HOD", "AVC"}
)

OBSERVATORY_LEADERSHIP_COVERAGE_MANAGER_ROLES: frozenset[str] = frozenset({"HOU", "HOD", "AVC"})

OBSERVATORY_SCOPE_SCAN_DAILY_LIMIT_MESSAGE = (
    "A leadership AI brief was already generated for this scope today. "
    "You can run it again tomorrow."
)

ACTIVE_OBSERVATORY_RUN_STATUSES: frozenset[str] = frozenset(
    {
        ObservatoryAnalysisRun.Status.PENDING,
        ObservatoryAnalysisRun.Status.SNAPSHOT_READY,
        ObservatoryAnalysisRun.Status.PILLARS_QUEUED,
        ObservatoryAnalysisRun.Status.PILLARS_RUNNING,
        ObservatoryAnalysisRun.Status.SYNTHESIS_QUEUED,
        ObservatoryAnalysisRun.Status.SYNTHESIS_RUNNING,
    }
)


_TERMINAL_BRIEF_STATUSES: frozenset[str] = frozenset(
    {
        ObservatoryAnalysisRun.Status.COMPLETED,
        ObservatoryAnalysisRun.Status.FAILED,
        ObservatoryAnalysisRun.Status.PARTIAL,
    }
)


@dataclass(frozen=True)
class ObservatoryAIBriefScopeStatus:
    """Display-only AI brief lifecycle state for one leadership cohort (Phase AI-6F)."""

    status: str
    label: str
    completed_at: datetime | None
    created_at: datetime | None
    run_id: int | None
    is_stale: bool
    age_days: int | None
    message: str
    overview_line: str
    css_modifier: str

    def for_template(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "label": self.label,
            "completed_at": self.completed_at,
            "created_at": self.created_at,
            "run_id": self.run_id,
            "is_stale": self.is_stale,
            "age_days": self.age_days,
            "message": self.message,
            "overview_line": self.overview_line,
            "css_modifier": self.css_modifier,
        }


def observatory_ordered_matching_ai_runs(
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
    prefetched_runs: Sequence[ObservatoryAnalysisRun] | None = None,
) -> tuple[ObservatoryAnalysisRun, ...]:
    """
    Newest-first runs restricted to snapshot ``scope_type == active.scope_type``, then cohort-matched
    (same 80-row cap semantics as Phase 6A latest-run selection when using the database path).
    """
    if active.scope_type == LeadershipScopeType.NONE:
        return ()
    want = str(active.scope_type)

    if prefetched_runs is None:
        candidates = list(
            ObservatoryAnalysisRun.objects.select_related("snapshot")
            .filter(snapshot__scope_type=want)
            .order_by("-created_at")[:80]
        )
    else:
        candidates = []
        for run in prefetched_runs:
            if str(run.snapshot.scope_type).strip() != want:
                continue
            candidates.append(run)
            if len(candidates) >= 80:
                break

    out: list[ObservatoryAnalysisRun] = []
    for run in candidates:
        if observatory_snapshot_matches_scope(
            run.snapshot,
            active,
            live_measurement_input_hash=live_measurement_input_hash,
        ):
            out.append(run)
    return tuple(out)


def observatory_ai_brief_status_for_scope(
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
    prefetched_runs: Sequence[ObservatoryAnalysisRun] | None = None,
    stale_days: int | None = None,
) -> ObservatoryAIBriefScopeStatus:
    """Deterministic persisted AI brief status for UI (never calls OpenAI or Celery — Phase AI-6F)."""
    stale_n = stale_days if stale_days is not None else int(
        getattr(settings, "OBSERVATORY_AI_BRIEF_STALE_DAYS", 7)
    )

    if active.scope_type == LeadershipScopeType.NONE:
        return ObservatoryAIBriefScopeStatus(
            status="missing",
            label="Missing",
            completed_at=None,
            created_at=None,
            run_id=None,
            is_stale=False,
            age_days=None,
            message="No AI brief has been generated for this scope yet.",
            overview_line="AI brief: Not generated for this scope yet",
            css_modifier="missing",
        )

    matches = observatory_ordered_matching_ai_runs(
        active,
        live_measurement_input_hash=live_measurement_input_hash,
        prefetched_runs=prefetched_runs,
    )

    first_active = next((r for r in matches if r.status in ACTIVE_OBSERVATORY_RUN_STATUSES), None)
    if first_active is not None:
        return ObservatoryAIBriefScopeStatus(
            status="running",
            label="Running",
            completed_at=first_active.completed_at,
            created_at=first_active.created_at,
            run_id=first_active.pk,
            is_stale=False,
            age_days=None,
            message="AI brief is being generated for this scope.",
            overview_line="AI brief: Running in background",
            css_modifier="running",
        )

    first_terminal = next((r for r in matches if r.status in _TERMINAL_BRIEF_STATUSES), None)

    if first_terminal is None:
        return ObservatoryAIBriefScopeStatus(
            status="missing",
            label="Missing",
            completed_at=None,
            created_at=None,
            run_id=None,
            is_stale=False,
            age_days=None,
            message="No AI brief has been generated for this scope yet.",
            overview_line="AI brief: Not generated for this scope yet",
            css_modifier="missing",
        )

    ref_raw = first_terminal.completed_at or first_terminal.created_at
    crt = first_terminal.created_at
    rid = first_terminal.pk
    age = None
    gen_display = ""
    if ref_raw is not None:
        ref_tz = timezone.localtime(ref_raw) if timezone.is_aware(ref_raw) else timezone.localtime(
            timezone.make_aware(ref_raw, dt_tz.utc)
        )
        age = max(0, (timezone.now().date() - ref_tz.date()).days)
        gen_display = date_format(ref_tz, format="j M Y", use_l10n=True)

    if first_terminal.status == ObservatoryAnalysisRun.Status.FAILED:
        return ObservatoryAIBriefScopeStatus(
            status="failed",
            label="Failed",
            completed_at=first_terminal.completed_at,
            created_at=crt,
            run_id=rid,
            is_stale=False,
            age_days=age,
            message="Latest AI brief attempt failed.",
            overview_line="AI brief: Latest attempt failed",
            css_modifier="failed",
        )

    if first_terminal.status == ObservatoryAnalysisRun.Status.PARTIAL:
        return ObservatoryAIBriefScopeStatus(
            status="partial",
            label="Partial",
            completed_at=first_terminal.completed_at,
            created_at=crt,
            run_id=rid,
            is_stale=False,
            age_days=age,
            message="Latest AI brief is incomplete.",
            overview_line="AI brief: Latest run incomplete",
            css_modifier="partial",
        )

    assert first_terminal.status == ObservatoryAnalysisRun.Status.COMPLETED
    if age is not None and age >= stale_n:
        return ObservatoryAIBriefScopeStatus(
            status="stale",
            label="Stale",
            completed_at=first_terminal.completed_at,
            created_at=crt,
            run_id=rid,
            is_stale=True,
            age_days=age,
            message="AI brief exists but may need refreshing.",
            overview_line=f"AI brief: Stale · generated {age} days ago",
            css_modifier="stale",
        )

    overview_ready = (
        f"AI brief: Available · generated {gen_display}" if gen_display else "AI brief: Available · generated recently"
    )
    return ObservatoryAIBriefScopeStatus(
        status="ready",
        label="Ready",
        completed_at=first_terminal.completed_at,
        created_at=crt,
        run_id=rid,
        is_stale=False,
        age_days=age,
        message="AI brief available for this scope.",
        overview_line=overview_ready,
        css_modifier="ready",
    )


def observatory_openai_configured() -> bool:
    """True when deterministic demo mode or a non-blank OpenAI key is configured."""
    if bool(getattr(settings, "AI_DEMO_MODE", False)):
        return True
    key = getattr(settings, "OPENAI_API_KEY", None)
    return bool(str(key or "").strip())


def observatory_scope_scan_daily_limit_applies(user: AbstractBaseUser | None) -> bool:
    """Once-per-local-day scan cap for PC / HoU / HoD / AVC only (Phase AI-8F)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return False
    return user_effective_role_in(user, *OBSERVATORY_LEADERSHIP_SCAN_ROLES)


def observatory_user_may_start_scope_scan(user: AbstractBaseUser | None) -> bool:
    """Superuser or scoped leadership roles may POST a single-scope Observatory scan."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return user_effective_role_in(user, *OBSERVATORY_LEADERSHIP_SCAN_ROLES)


def observatory_user_may_use_coverage_manager(user: AbstractBaseUser | None) -> bool:
    """Superuser or HoU / HoD / AVC may use the AI brief coverage manager (not PC or VC)."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return user_effective_role_in(user, *OBSERVATORY_LEADERSHIP_COVERAGE_MANAGER_ROLES)


def _run_created_on_local_date(run: ObservatoryAnalysisRun, on_date) -> bool:
    created = run.created_at
    if created is None:
        return False
    if timezone.is_aware(created):
        created_local = timezone.localtime(created)
    else:
        created_local = timezone.localtime(timezone.make_aware(created, dt_tz.utc))
    return created_local.date() == on_date


def observatory_scope_has_scan_created_today(
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
    prefetched_runs: Sequence[ObservatoryAnalysisRun] | None = None,
    on_date=None,
) -> bool:
    """
    True when any ``ObservatoryAnalysisRun`` was **created** today (local) for this exact cohort.

    Any status counts (running, completed, failed, partial). Uses AI-6E cohort matching.
    """
    if active.scope_type == LeadershipScopeType.NONE:
        return False
    today = on_date if on_date is not None else timezone.localdate()
    for run in observatory_ordered_matching_ai_runs(
        active,
        live_measurement_input_hash=live_measurement_input_hash,
        prefetched_runs=prefetched_runs,
    ):
        if _run_created_on_local_date(run, today):
            return True
    return False


@dataclass(frozen=True)
class ObservatoryScopeScanDailyLimitStatus:
    """Display-only daily scan cap for leadership users (Phase AI-8F)."""

    applies: bool
    exhausted: bool
    message: str

    def for_template(self) -> dict[str, Any]:
        return {
            "applies": self.applies,
            "exhausted": self.exhausted,
            "message": self.message,
        }


def observatory_scope_scan_daily_limit_status(
    user: AbstractBaseUser | None,
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
    prefetched_runs: Sequence[ObservatoryAnalysisRun] | None = None,
) -> ObservatoryScopeScanDailyLimitStatus:
    if not observatory_scope_scan_daily_limit_applies(user):
        return ObservatoryScopeScanDailyLimitStatus(
            applies=False,
            exhausted=False,
            message="",
        )
    exhausted = observatory_scope_has_scan_created_today(
        active,
        live_measurement_input_hash=live_measurement_input_hash,
        prefetched_runs=prefetched_runs,
    )
    return ObservatoryScopeScanDailyLimitStatus(
        applies=True,
        exhausted=exhausted,
        message=OBSERVATORY_SCOPE_SCAN_DAILY_LIMIT_MESSAGE if exhausted else "",
    )


def has_active_observatory_scan() -> bool:
    """True if any analysis run is still in a non-terminal in-progress state."""
    return ObservatoryAnalysisRun.objects.filter(status__in=ACTIVE_OBSERVATORY_RUN_STATUSES).exists()


def _normalized_scope_compare_label(raw: str) -> str:
    """Lowercase whitespace-normalized leadership label comparison (deterministic only)."""
    return " ".join(str(raw or "").strip().split()).lower()


def _materialized_course_ids_from_snapshot_json(
    sj: Mapping[str, Any] | dict[str, Any] | None,
) -> tuple[int, ...] | None:
    """
    Prefer explicit cohort materialization Phase AI-6E wrote at freeze time.
    Fallback: ``filter_context`` may carry ``course_ids`` on preview-heavy snapshots only.
    """
    if not isinstance(sj, Mapping):
        return None

    if "snapshot_materialized_course_ids" in sj:
        raw_ids = sj.get("snapshot_materialized_course_ids") or []
        if not isinstance(raw_ids, list):
            return None
        out_embed: list[int] = []
        for x in raw_ids:
            try:
                out_embed.append(int(x))
            except (TypeError, ValueError):
                continue
        if len(out_embed) != len(raw_ids):
            return None  # malformed; refuse match (prefer empty-state over wrong brief)
        return tuple(sorted(out_embed))

    fc = sj.get("filter_context")
    if isinstance(fc, Mapping):
        fc_ids = fc.get("course_ids")
        if isinstance(fc_ids, list) and fc_ids:
            fc_out: list[int] = []
            for x in fc_ids:
                try:
                    fc_out.append(int(x))
                except (TypeError, ValueError):
                    continue
            if fc_out:
                return tuple(sorted(fc_out))
    return None


def observatory_snapshot_matches_scope(
    snap: ObservatoryMetricSnapshot,
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
) -> bool:
    """
    True when persisted snapshot ``snap`` identifies the **same Observatory cohort**
    as ``active`` — never widening a narrower selected scope onto a broader scan.

    Phase AI-6E: when ``snapshot_materialized_course_ids`` exists on frozen JSON, require exact
    set equality with ``active.course_ids``. Legacy rows without IDs require identical
    normalized ``scope_label`` and identical canonical ``input_hash`` to live measurement JSON.
    """
    if snap is None or active is None:
        return False
    if active.scope_type == LeadershipScopeType.NONE:
        return False

    st_snap = str(snap.scope_type or "").strip()
    st_active = str(active.scope_type)
    if st_snap != st_active:
        return False

    sj = snap.snapshot_json if isinstance(getattr(snap, "snapshot_json", None), dict) else {}
    fid = _materialized_course_ids_from_snapshot_json(sj)
    cohort_active = tuple(sorted(int(i) for i in active.course_ids))

    if fid is not None:
        # Exact cohort equality — excludes broader unit snapshots when viewing specialization, etc.
        return tuple(fid) == cohort_active

    # Legacy snapshots (frozen before cohort materialization): conservative — noisy labels may
    # collide; refuse unless the full measurement fingerprint agrees.
    lab_snap = _normalized_scope_compare_label(str(snap.scope_label or ""))
    lab_act = _normalized_scope_compare_label(str(active.display_label or ""))
    if lab_snap != lab_act:
        return False

    h_snap = str(snap.input_hash or "").strip()
    h_live = str(live_measurement_input_hash or "").strip()
    return bool(h_snap and h_live and h_snap == h_live)


def analysis_run_matches_scope(
    run: ObservatoryAnalysisRun,
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
) -> bool:
    """Thin wrapper — ``run.snapshot`` cohort matches ``active`` for AI brief safety."""
    if run is None or run.snapshot_id is None:
        return False
    return observatory_snapshot_matches_scope(
        run.snapshot, active, live_measurement_input_hash=live_measurement_input_hash
    )


def latest_observatory_run_for_scope(
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
) -> ObservatoryAnalysisRun | None:
    """Most recent analysis run whose frozen snapshot matches ``active`` (any status)."""
    if active.scope_type == LeadershipScopeType.NONE:
        return None
    qs = (
        ObservatoryAnalysisRun.objects.select_related("snapshot", "created_by", "synthesis")
        .prefetch_related("pillar_analyses")
        .filter(snapshot__scope_type=str(active.scope_type))
        .order_by("-created_at")[:80]
    )
    for run in qs:
        if observatory_snapshot_matches_scope(
            run.snapshot, active, live_measurement_input_hash=live_measurement_input_hash
        ):
            return run
    return None


def observatory_scan_active_for_this_scope(
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
) -> bool:
    """True if a non-terminal in-progress run exists whose snapshot matches ``active``."""
    if active.scope_type == LeadershipScopeType.NONE:
        return False
    qs = (
        ObservatoryAnalysisRun.objects.filter(
            status__in=ACTIVE_OBSERVATORY_RUN_STATUSES,
            snapshot__scope_type=str(active.scope_type),
        )
        .select_related("snapshot")
        .order_by("-created_at")[:80]
    )
    for run in qs:
        if observatory_snapshot_matches_scope(
            run.snapshot, active, live_measurement_input_hash=live_measurement_input_hash
        ):
            return True
    return False


OBSERVATORY_AI_BRIEF_ELIGIBLE_BULK_QUEUE_STATUSES: frozenset[str] = frozenset(
    {"missing", "stale", "failed", "partial"}
)


def observatory_scope_needs_ai_brief_scan(
    status: str | ObservatoryAIBriefScopeStatus,
) -> bool:
    """
    True when a scope should be offered for Observatory AI brief (re-)generation (Phase AI-6G).

    Eligible: missing, stale, failed, partial. Not eligible: ready, running.
    """
    if isinstance(status, ObservatoryAIBriefScopeStatus):
        st = str(status.status or "").strip().lower()
    else:
        st = str(status or "").strip().lower()
    return st in OBSERVATORY_AI_BRIEF_ELIGIBLE_BULK_QUEUE_STATUSES


@dataclass(frozen=True)
class ObservatoryBulkChildScanTarget:
    """One visible constellation child evaluated for bulk AI brief coverage (Phase AI-6G)."""

    scope: LeadershipCourseScope
    label: str
    status: str
    message: str


@dataclass(frozen=True)
class ObservatoryAIBriefBulkCoverageDashboard:
    """Counts derived from constellation minis — display + bulk-queue planning (Phase AI-6G)."""

    visible_children: int
    missing: int
    stale: int
    failed: int
    partial: int
    ready: int
    running: int

    def for_template(self) -> dict[str, Any]:
        needing = self.missing + self.stale + self.failed + self.partial
        return {
            "visible_children": self.visible_children,
            "missing": self.missing,
            "stale": self.stale,
            "failed": self.failed,
            "partial": self.partial,
            "ready": self.ready,
            "running": self.running,
            "needing_attention": needing,
        }


def observatory_ai_brief_bulk_child_scan_targets(
    minis: Sequence[ObservatoryConstellationMini],
    *,
    prefetched_runs: Sequence[ObservatoryAnalysisRun],
    stale_days: int | None = None,
) -> tuple[list[ObservatoryBulkChildScanTarget], ObservatoryAIBriefBulkCoverageDashboard]:
    """
    One target row per visible constellation mini, plus aggregated AI brief lifecycle counts.

    Never trusts client-supplied labels: callers must pass minis resolved from
    ``build_observatory_scope_constellation`` on the server.
    """
    missing_n = stale_n = failed_n = partial_ct = ready = running = 0
    targets: list[ObservatoryBulkChildScanTarget] = []
    for mini in minis:
        snap = build_observatory_snapshot(mini.scope)
        live_h = canonical_json_hash(snap.to_jsonable())
        st_ai = observatory_ai_brief_status_for_scope(
            mini.scope,
            live_measurement_input_hash=live_h,
            prefetched_runs=prefetched_runs,
            stale_days=stale_days,
        )
        key = str(st_ai.status or "").strip().lower()
        if key == "missing":
            missing_n += 1
        elif key == "stale":
            stale_n += 1
        elif key == "failed":
            failed_n += 1
        elif key == "partial":
            partial_ct += 1
        elif key == "ready":
            ready += 1
        elif key == "running":
            running += 1
        targets.append(
            ObservatoryBulkChildScanTarget(
                scope=mini.scope,
                label=mini.display_name,
                status=key,
                message=st_ai.message,
            )
        )
    dash = ObservatoryAIBriefBulkCoverageDashboard(
        visible_children=len(minis),
        missing=missing_n,
        stale=stale_n,
        failed=failed_n,
        partial=partial_ct,
        ready=ready,
        running=running,
    )
    return targets, dash


@dataclass(frozen=True)
class ObservatoryBulkAiBriefQueuePlan:
    """Server-side bulk AI brief queue plan for constellation children (Phase AI-6G / AI-6H)."""

    scopes_to_queue: list[LeadershipCourseScope]
    visible_child_count: int
    eligible_count: int
    skipped_ready_count: int
    skipped_running_count: int
    skipped_duplicate_active_count: int
    skipped_daily_limit_count: int
    skipped_limit_count: int


def observatory_plan_bulk_ai_brief_child_queue(
    minis: Sequence[ObservatoryConstellationMini],
    *,
    prefetched_runs: Sequence[ObservatoryAnalysisRun],
    stale_days: int | None = None,
    bulk_limit: int,
    apply_daily_scan_limit: bool = False,
) -> ObservatoryBulkAiBriefQueuePlan:
    """
    Plan bulk Observatory AI brief enqueue (Phase AI-6G / AI-6H): ordered candidates, counts for audit.

    ``eligible_count`` is the number of visible children that would be queued without a per-submit cap
    (needs AI brief attention and no duplicate active cohort pipeline run).
    ``skipped_duplicate_active_count`` counts otherwise-eligible children skipped because an active matching
    cohort run already exists (final guard; distinct from AI brief status ``running`` when those diverge).
    ``skipped_limit_count`` is eligible children excluded solely due to ``bulk_limit``.
    """
    try:
        cap = int(bulk_limit)
    except (TypeError, ValueError):
        cap = 10
    cap = max(1, cap)

    visible_child_count = len(minis)
    skipped_ready_count = 0
    skipped_running_count = 0
    skipped_duplicate_active_count = 0
    skipped_daily_limit_count = 0
    candidates: list[LeadershipCourseScope] = []

    for mini in minis:
        snap = build_observatory_snapshot(mini.scope)
        live_h = canonical_json_hash(snap.to_jsonable())
        st_ai = observatory_ai_brief_status_for_scope(
            mini.scope,
            live_measurement_input_hash=live_h,
            prefetched_runs=prefetched_runs,
            stale_days=stale_days,
        )
        sk = str(st_ai.status).strip().lower()
        if sk == "running":
            skipped_running_count += 1
            continue
        if sk == "ready":
            skipped_ready_count += 1
            continue
        if not observatory_scope_needs_ai_brief_scan(st_ai):
            continue
        if apply_daily_scan_limit and observatory_scope_has_scan_created_today(
            mini.scope,
            live_measurement_input_hash=live_h,
            prefetched_runs=prefetched_runs,
        ):
            skipped_daily_limit_count += 1
            continue
        if observatory_scan_active_for_this_scope(mini.scope, live_measurement_input_hash=live_h):
            skipped_duplicate_active_count += 1
            continue
        candidates.append(mini.scope)

    eligible_count = len(candidates)
    scopes_to_queue = candidates[:cap]
    skipped_limit_count = eligible_count - len(scopes_to_queue)

    return ObservatoryBulkAiBriefQueuePlan(
        scopes_to_queue=scopes_to_queue,
        visible_child_count=visible_child_count,
        eligible_count=eligible_count,
        skipped_ready_count=skipped_ready_count,
        skipped_running_count=skipped_running_count,
        skipped_duplicate_active_count=skipped_duplicate_active_count,
        skipped_daily_limit_count=skipped_daily_limit_count,
        skipped_limit_count=skipped_limit_count,
    )


def observatory_select_child_scopes_for_bulk_ai_brief_queue(
    minis: Sequence[ObservatoryConstellationMini],
    *,
    prefetched_runs: Sequence[ObservatoryAnalysisRun],
    stale_days: int | None = None,
    bulk_limit: int,
) -> list[LeadershipCourseScope]:
    """
    Visible constellation children needing an AI brief, in constellation order, capped by ``bulk_limit``.

    Skips ready and running observations (via AI-6F status helper) and duplicate active cohort runs
    (``observatory_scan_active_for_this_scope``).
    """
    return observatory_plan_bulk_ai_brief_child_queue(
        minis,
        prefetched_runs=prefetched_runs,
        stale_days=stale_days,
        bulk_limit=bulk_limit,
    ).scopes_to_queue


def observatory_show_other_scope_completed_brief_superuser_note(
    active: LeadershipCourseScope,
    *,
    live_measurement_input_hash: str,
    matched_run_is_none: bool,
    requesting_user_is_superuser: bool,
) -> bool:
    """
    Muted UX hint only: a COMPLETED AI brief exists in the database but not for ``active``.
    Leadership users never see this (caller passes ``requesting_user_is_superuser=False``).
    """
    if not requesting_user_is_superuser or not matched_run_is_none:
        return False
    if active.scope_type == LeadershipScopeType.NONE:
        return False
    for run in ObservatoryAnalysisRun.objects.filter(
        status=ObservatoryAnalysisRun.Status.COMPLETED,
    ).select_related("snapshot").order_by("-created_at")[:60]:
        if not observatory_snapshot_matches_scope(
            run.snapshot, active, live_measurement_input_hash=live_measurement_input_hash
        ):
            return True
    return False


def pillar_label_by_key() -> dict[str, str]:
    return {p.key: p.label for p in PILLARS}
