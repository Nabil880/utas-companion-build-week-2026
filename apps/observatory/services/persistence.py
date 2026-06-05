"""
Freeze Observatory measurement snapshots and create analysis-run scaffolding.

Phase 2B: persistence only from this module's entrypoints — no external AI.

Phase 2D.2: background execution uses OpenAI via ``apps.observatory.tasks`` → ``analysis_ai``;
this module does not enqueue Celery automatically.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone as dt_timezone
from typing import Any

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.catalog.leadership_course_scope import LeadershipCourseScope
from apps.observatory.models import (
    ObservatoryAnalysisRun,
    ObservatoryMetricSnapshot,
    ObservatoryPillarAnalysis,
    ObservatorySynthesis,
)
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.workflows.models import AuditLog


def canonical_json_hash(data: dict[str, Any]) -> str:
    """SHA-256 of canonical JSON (sorted keys, compact separators)."""
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def count_metrics(snapshot_json: dict[str, Any]) -> int:
    n = 0
    for pillar in snapshot_json.get("pillars") or []:
        if isinstance(pillar, dict):
            n += len(pillar.get("metrics") or [])
    return n


def count_courses_from_snapshot(snapshot_json: dict[str, Any]) -> int:
    """
    Course count embedded in snapshot JSON, if present.

    Current Measurement Engine ``to_jsonable()`` does not include course ids;
    callers may still denormalize ``course_count`` on the model from scope.
    """
    v = snapshot_json.get("course_count")
    if isinstance(v, int) and v >= 0:
        return v
    codes = snapshot_json.get("course_codes")
    if isinstance(codes, list):
        return len(codes)
    return 0


def _parse_generated_at(iso_str: str) -> datetime:
    if not iso_str or not isinstance(iso_str, str):
        return timezone.now()
    s = iso_str.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return timezone.now()
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, dt_timezone.utc)
    return dt


def freeze_observatory_snapshot(scope: LeadershipCourseScope) -> ObservatoryMetricSnapshot:
    """
    Build the live measurement snapshot and persist an immutable JSON copy.

    Phase AI-6E: embed materialized cohort identity on frozen JSON so UI can scope-match
    AI briefs deterministically without widening a narrower selected view onto a broader
    scan (migration-free; included in canonical ``input_hash``).
    """
    snap = build_observatory_snapshot(scope)
    data = snap.to_jsonable()
    data["snapshot_materialized_course_ids"] = sorted(int(x) for x in scope.course_ids)
    data["snapshot_materialized_course_codes"] = sorted(str(c) for c in scope.course_codes)
    h = canonical_json_hash(data)
    mc = count_metrics(data)
    cc_json = count_courses_from_snapshot(data)
    cc_scope = len(scope.course_ids)
    course_count = max(cc_json, cc_scope)
    gen_at = _parse_generated_at(str(data.get("generated_at") or ""))
    return ObservatoryMetricSnapshot.objects.create(
        snapshot_json=data,
        snapshot_version=str(data.get("snapshot_version") or ""),
        scope_type=str(data.get("scope_type") or ""),
        scope_label=str(data.get("scope_label") or ""),
        generated_at=gen_at,
        input_hash=h,
        course_count=course_count,
        metric_count=mc,
    )


def create_observatory_analysis_run(user, scope: LeadershipCourseScope) -> ObservatoryAnalysisRun:
    """
    Superuser or scoped leadership (PC / HoU / HoD / AVC): freeze snapshot, run scaffolding, audit.

    Does not enqueue Celery or call AI. Caller must enforce daily limits and scope boundaries (Phase AI-8F).
    """
    from apps.observatory.services.scan_ui import observatory_user_may_start_scope_scan

    if not observatory_user_may_start_scope_scan(user):
        raise PermissionDenied(
            "Observatory analysis runs require superuser or scoped leadership access."
        )

    with transaction.atomic():
        metric = freeze_observatory_snapshot(scope)
        run = ObservatoryAnalysisRun.objects.create(
            snapshot=metric,
            created_by=user,
            status=ObservatoryAnalysisRun.Status.SNAPSHOT_READY,
            started_at=timezone.now(),
        )
        pillars = metric.snapshot_json.get("pillars") or []
        pillar_keys: list[str] = []
        for p in pillars:
            if not isinstance(p, dict):
                continue
            key = str(p.get("key") or "").strip()
            if not key:
                continue
            pillar_keys.append(key)
            ObservatoryPillarAnalysis.objects.create(
                run=run,
                pillar_key=key,
                status=ObservatoryPillarAnalysis.Status.PENDING,
            )
        if len(pillar_keys) != 5:
            raise RuntimeError(
                f"Frozen snapshot must yield five pillar keys for analysis scaffolding (got {len(pillar_keys)})."
            )
        ObservatorySynthesis.objects.create(
            run=run,
            status=ObservatorySynthesis.Status.PENDING,
        )
        AuditLog.objects.create(
            actor=user,
            action="OBSERVATORY_SCAN_STARTED",
            entity_type="ObservatoryAnalysisRun",
            entity_id=str(run.pk),
            after={
                "snapshot_id": metric.pk,
                "scope_type": metric.scope_type,
                "scope_label": metric.scope_label,
                "input_hash": metric.input_hash,
            },
        )
    return run
