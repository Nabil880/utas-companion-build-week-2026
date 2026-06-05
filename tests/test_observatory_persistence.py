"""Phase 2B: Observatory persistence (frozen snapshots + analysis run scaffolding)."""

from __future__ import annotations

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.test import TestCase

from apps.catalog.leadership_course_scope import resolve_leadership_course_scope
from apps.dashboard.audit_display import build_audit_log_display
from apps.observatory.models import (
    ObservatoryAnalysisRun,
    ObservatoryMetricSnapshot,
    ObservatoryPillarAnalysis,
    ObservatorySynthesis,
)
from apps.observatory.services import registry
from apps.observatory.services.measurement import build_observatory_snapshot
from apps.observatory.services.persistence import (
    canonical_json_hash,
    create_observatory_analysis_run,
    freeze_observatory_snapshot,
)
from apps.workflows.models import AuditLog
from utascompanion import celery as ut_celery

User = get_user_model()


def _measurement_json_for_compare(d: dict) -> dict:
    """Strip volatile / persistence-only keys from frozen JSON for measurement equivalence."""
    skip = {"generated_at", "snapshot_materialized_course_ids", "snapshot_materialized_course_codes"}
    return {k: v for k, v in d.items() if k not in skip}


def _snapshot_body_equal(a: dict, b: dict) -> bool:
    """Compare JSONable bodies; ``generated_at`` may differ between back-to-back builds."""

    def strip(d: dict) -> dict:
        d2 = _measurement_json_for_compare(d)
        return {k: v for k, v in d2.items() if k != "generated_at"}

    return strip(a) == strip(b)


class ObservatoryPersistenceFreezeTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser("obs_pers_su", "ops@t.invalid", "x")

    def test_freeze_stores_equivalent_snapshot_json(self):
        scope = resolve_leadership_course_scope(self.su)
        live = build_observatory_snapshot(scope)
        live_json = live.to_jsonable()
        frozen = freeze_observatory_snapshot(scope)
        self.assertTrue(_snapshot_body_equal(frozen.snapshot_json, live_json))
        self.assertEqual(
            tuple(frozen.snapshot_json.get("snapshot_materialized_course_ids") or ()),
            tuple(sorted(scope.course_ids)),
        )
        self.assertEqual(frozen.snapshot_version, live_json["snapshot_version"])
        self.assertEqual(frozen.scope_type, live_json["scope_type"])
        self.assertEqual(frozen.scope_label, live_json["scope_label"])

    def test_canonical_json_hash_stable(self):
        d = {"b": 1, "a": {"z": 3, "y": 2}}
        self.assertEqual(canonical_json_hash(d), canonical_json_hash(d))
        self.assertEqual(
            canonical_json_hash(d),
            canonical_json_hash({"a": {"y": 2, "z": 3}, "b": 1}),
        )

    def test_snapshot_json_serializable(self):
        scope = resolve_leadership_course_scope(self.su)
        frozen = freeze_observatory_snapshot(scope)
        json.dumps(frozen.snapshot_json, default=str)


class ObservatoryAnalysisRunCreateTests(TestCase):
    def setUp(self):
        self.su = User.objects.create_superuser("obs_pers_su2", "ops2@t.invalid", "x")
        self.staff = User.objects.create_user("obs_pers_st", "st@t.invalid", "pw")
        self.scope = resolve_leadership_course_scope(self.su)

    def test_create_requires_superuser(self):
        with self.assertRaises(PermissionDenied):
            create_observatory_analysis_run(self.staff, self.scope)

    @mock.patch.object(ut_celery.app, "send_task")
    def test_create_scaffolding_and_audit(self, send_task_mock):
        run = create_observatory_analysis_run(self.su, self.scope)
        send_task_mock.assert_not_called()

        self.assertEqual(ObservatoryMetricSnapshot.objects.count(), 1)
        self.assertEqual(ObservatoryAnalysisRun.objects.count(), 1)
        self.assertEqual(ObservatoryPillarAnalysis.objects.count(), 5)
        self.assertEqual(ObservatorySynthesis.objects.count(), 1)

        self.assertEqual(run.status, ObservatoryAnalysisRun.Status.SNAPSHOT_READY)
        self.assertEqual(run.snapshot_id, ObservatoryMetricSnapshot.objects.get().pk)

        keys = set(run.pillar_analyses.values_list("pillar_key", flat=True))
        expected = {p.key for p in registry.PILLARS}
        self.assertEqual(keys, expected)
        frozen_keys = [
            p["key"]
            for p in run.snapshot.snapshot_json.get("pillars", [])
            if isinstance(p, dict) and p.get("key")
        ]
        self.assertEqual(set(frozen_keys), expected)

        syn = ObservatorySynthesis.objects.get(run=run)
        self.assertEqual(syn.status, ObservatorySynthesis.Status.PENDING)

        log = AuditLog.objects.get(action="OBSERVATORY_SCAN_STARTED")
        self.assertEqual(log.entity_type, "ObservatoryAnalysisRun")
        self.assertEqual(log.entity_id, str(run.pk))
        self.assertEqual(log.actor_id, self.su.pk)
        after = log.after or {}
        self.assertEqual(after.get("snapshot_id"), run.snapshot_id)
        self.assertEqual(after.get("scope_type"), run.snapshot.scope_type)
        self.assertEqual(after.get("scope_label"), run.snapshot.scope_label)
        self.assertEqual(after.get("input_hash"), run.snapshot.input_hash)

        disp = build_audit_log_display(log)
        self.assertEqual(disp["module_label"], "The Observatory")
        self.assertEqual(disp["activity_label"], "Observatory scan started")
