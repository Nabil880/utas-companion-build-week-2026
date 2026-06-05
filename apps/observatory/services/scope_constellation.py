"""
Observatory Scope Constellation (Phase 5A / 5C).

Read-only role-aware hierarchical scope navigation: mini dwarfs represent child
scopes under the current active scope. GET parameters select a child; the main
Observatory snapshot uses the resolved active scope. **Phase 5C** rejects invalid,
malformed, or out-of-role-home GET scope selections (safe fallback to home; optional
redirect on overview GET). **Phase 5C.1** sanitizes POST redirect query strings using
the same validation. **Phase 5D** adds a read-only cosmic breadcrumb trail derived from
``home_scope`` and ``active_scope`` only (no new scope rules). No persistence or workflow writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlencode

from django.contrib.auth.models import AbstractBaseUser
from django.urls import reverse

from apps.accounts.role_resolution import user_effective_role_in
from apps.catalog.leadership_course_scope import (
    LeadershipCourseScope,
    LeadershipScopeType,
    get_course_queryset_for_scope,
    get_courses_for_branch,
    get_courses_for_department,
    get_courses_for_specialization,
    get_courses_for_unit,
    leadership_department_label_matches,
    leadership_unit_label_matches,
    resolve_leadership_course_scope,
    _normalize_specialization,
    _scope_from_queryset,
    _specialization_labels_match,
)

SCOPE_NODE_TYPE = "scope_node_type"
SCOPE_NODE_KEY = "scope_node_key"
SN_BRANCH = "sn_branch"
SN_DEPARTMENT = "sn_department"
SN_UNIT = "sn_unit"

OBSERVATORY_ACCESS_ROLES = frozenset({"HOU", "HOD", "AVC", "VC", "PROGRAM_COORDINATOR"})


def observatory_overview_allowed(user: AbstractBaseUser | None) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not user_effective_role_in(user, *OBSERVATORY_ACCESS_ROLES):
        return False
    if user_effective_role_in(user, "PROGRAM_COORDINATOR"):
        home = resolve_leadership_course_scope(user)
        return home.scope_type == LeadershipScopeType.SPECIALIZATION
    return True


def _first_str(get_params: Mapping[str, Any] | None, name: str) -> str:
    if not get_params:
        return ""
    v = get_params.get(name)
    if isinstance(v, (list, tuple)):
        v = v[0] if v else ""
    return str(v or "").strip()


def _scope_sig(sc: LeadershipCourseScope) -> tuple[Any, str, str, str, str]:
    return (
        sc.scope_type,
        (sc.branch or "").strip(),
        (sc.department or "").strip(),
        (sc.unit or "").strip(),
        (sc.specialization or "").strip(),
    )


def _primary_key_for_scope(sc: LeadershipCourseScope) -> str:
    if sc.scope_type == LeadershipScopeType.BRANCH:
        return (sc.branch or "").strip()
    if sc.scope_type == LeadershipScopeType.DEPARTMENT:
        return (sc.department or "").strip()
    if sc.scope_type == LeadershipScopeType.UNIT:
        return (sc.unit or "").strip()
    if sc.scope_type == LeadershipScopeType.SPECIALIZATION:
        return (sc.specialization or "").strip()
    return ""


def _short_label(sc: LeadershipCourseScope) -> str:
    pk = _primary_key_for_scope(sc)
    if len(pk) <= 22:
        return pk
    return pk[:19] + "…"


def _courses_subset_of_home(home: LeadershipCourseScope, target: LeadershipCourseScope) -> bool:
    """True if every course in target lies within home's materialized cohort (Phase 5C)."""
    if not target.course_ids:
        return False
    if home.scope_type == LeadershipScopeType.GLOBAL:
        return True
    if not home.course_ids:
        return False
    home_ids = set(home.course_ids)
    return all(cid in home_ids for cid in target.course_ids)


def _has_any_scope_get_param(get_params: Mapping[str, Any] | None) -> bool:
    if not get_params:
        return False
    return any(_first_str(get_params, k) for k in (SCOPE_NODE_TYPE, SCOPE_NODE_KEY, SN_BRANCH, SN_DEPARTMENT, SN_UNIT))


def _scope_get_malformed(get_params: Mapping[str, Any] | None) -> bool:
    """True if GET looks like a partial or invalid scope navigation attempt."""
    if not get_params:
        return False
    t = _first_str(get_params, SCOPE_NODE_TYPE)
    k = _first_str(get_params, SCOPE_NODE_KEY)
    if bool(t) ^ bool(k):
        return True
    if t and k:
        try:
            LeadershipScopeType(t.upper())
        except ValueError:
            return True
    if not t and not k:
        if any(_first_str(get_params, x) for x in (SN_BRANCH, SN_DEPARTMENT, SN_UNIT)):
            return True
    return False


def _candidate_path_anchored_to_home(home: LeadershipCourseScope, cand: LeadershipCourseScope) -> bool:
    """Enforce branch / department / unit boundaries for non-global homes (Phase 5C)."""
    ht = home.scope_type
    if ht == LeadershipScopeType.NONE:
        return False
    if ht == LeadershipScopeType.GLOBAL:
        return True
    hb = str(home.branch or "").strip()
    if ht == LeadershipScopeType.BRANCH:
        if not hb:
            return False
        return str(cand.branch or "").strip() == hb
    if ht == LeadershipScopeType.DEPARTMENT:
        if hb and str(cand.branch or "").strip() != hb:
            return False
        return leadership_department_label_matches(str(home.department or ""), str(cand.department or ""))
    if ht == LeadershipScopeType.UNIT:
        if hb and str(cand.branch or "").strip() != hb:
            return False
        if (home.department or "").strip() and not leadership_department_label_matches(
            str(home.department or ""), str(cand.department or "")
        ):
            return False
        if not leadership_unit_label_matches(str(home.unit or ""), str(cand.unit or "")):
            return False
        return cand.scope_type in (LeadershipScopeType.UNIT, LeadershipScopeType.SPECIALIZATION)
    if ht == LeadershipScopeType.SPECIALIZATION:
        if cand.scope_type != LeadershipScopeType.SPECIALIZATION:
            return False
        home_norm = _normalize_specialization(str(home.specialization or ""))
        if not home_norm:
            return False
        return _specialization_labels_match(home_norm, str(cand.specialization or ""))
    return False


def _accept_candidate_for_observatory(home: LeadershipCourseScope, cand: LeadershipCourseScope | None) -> bool:
    if cand is None:
        return False
    if home.scope_type == LeadershipScopeType.NONE:
        return False
    if cand.scope_type not in (
        LeadershipScopeType.BRANCH,
        LeadershipScopeType.DEPARTMENT,
        LeadershipScopeType.UNIT,
        LeadershipScopeType.SPECIALIZATION,
    ):
        return False
    if not cand.course_ids:
        return False
    if not _courses_subset_of_home(home, cand):
        return False
    if not _candidate_path_anchored_to_home(home, cand):
        return False
    return True


def observatory_home_overview_url(home: LeadershipCourseScope) -> str:
    """Canonical URL (path + query) that opens Observatory at the user's role home scope."""
    base = reverse("observatory:overview")
    if home.scope_type in (LeadershipScopeType.GLOBAL, LeadershipScopeType.NONE):
        return base
    if home.scope_type == LeadershipScopeType.BRANCH:
        b = str(home.branch or "").strip()
        if not b:
            return base
        return _overview_url({SCOPE_NODE_TYPE: str(LeadershipScopeType.BRANCH), SCOPE_NODE_KEY: b})
    if home.scope_type == LeadershipScopeType.DEPARTMENT:
        dep = str(home.department or "").strip()
        if not dep:
            return base
        q: dict[str, str] = {SCOPE_NODE_TYPE: str(LeadershipScopeType.DEPARTMENT), SCOPE_NODE_KEY: dep}
        if home.branch:
            q[SN_BRANCH] = str(home.branch)
        return _overview_url(q)
    if home.scope_type == LeadershipScopeType.UNIT:
        unit = str(home.unit or "").strip()
        if not unit:
            return base
        q = {SCOPE_NODE_TYPE: str(LeadershipScopeType.UNIT), SCOPE_NODE_KEY: unit}
        if home.branch:
            q[SN_BRANCH] = str(home.branch)
        if home.department:
            q[SN_DEPARTMENT] = str(home.department)
        return _overview_url(q)
    if home.scope_type == LeadershipScopeType.SPECIALIZATION:
        spec = str(home.specialization or "").strip()
        if not spec:
            return base
        q = {
            SCOPE_NODE_TYPE: str(LeadershipScopeType.SPECIALIZATION),
            SCOPE_NODE_KEY: spec,
        }
        if home.branch:
            q[SN_BRANCH] = str(home.branch)
        if home.department:
            q[SN_DEPARTMENT] = str(home.department)
        if home.unit:
            q[SN_UNIT] = str(home.unit)
        return _overview_url(q)
    return base


def _build_candidate_from_get(get_params: Mapping[str, Any] | None) -> LeadershipCourseScope | None:
    t = _first_str(get_params, SCOPE_NODE_TYPE)
    k = _first_str(get_params, SCOPE_NODE_KEY)
    if not t or not k:
        return None
    try:
        lt = LeadershipScopeType(t.upper())
    except ValueError:
        return None
    br = _first_str(get_params, SN_BRANCH)
    dep = _first_str(get_params, SN_DEPARTMENT)
    unit = _first_str(get_params, SN_UNIT)
    if lt == LeadershipScopeType.BRANCH:
        qs = get_courses_for_branch(k)
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.BRANCH,
            branch=k,
            department=None,
            unit=None,
            specialization=None,
            display_label=f"Branch · {k}",
            warnings=[],
            qs=qs,
        )
    if lt == LeadershipScopeType.DEPARTMENT:
        qs = get_courses_for_department(k, branch=br or None)
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.DEPARTMENT,
            branch=br or None,
            department=k,
            unit=None,
            specialization=None,
            display_label=f"Department · {k}",
            warnings=[],
            qs=qs,
        )
    if lt == LeadershipScopeType.UNIT:
        qs = get_courses_for_unit(k, department=dep or None, branch=br or None)
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.UNIT,
            branch=br or None,
            department=dep or None,
            unit=k,
            specialization=None,
            display_label=f"Unit · {k}",
            warnings=[],
            qs=qs,
        )
    if lt == LeadershipScopeType.SPECIALIZATION:
        qs = get_courses_for_specialization(
            k,
            unit=unit or None,
            department=dep or None,
            branch=br or None,
        )
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.SPECIALIZATION,
            branch=br or None,
            department=dep or None,
            unit=unit or None,
            specialization=k,
            display_label=f"Specialization · {k}",
            warnings=[],
            qs=qs,
        )
    return None


def _normalize_label_for_hierarchy_compare(label: str) -> str:
    """Comparable token for unit vs specialization collision checks (constellation hierarchy)."""
    return _normalize_specialization((label or "").strip())


def _cohort_specialization_labels(qs) -> frozenset[str]:
    return frozenset(
        str(s).strip()
        for s in qs.values_list("specialization", flat=True)
        if s and str(s).strip()
    )


def _is_unit_label_specialization_collision(unit_label: str, spec_labels: frozenset[str]) -> bool:
    """
    True when ``unit_label`` is the same organizational level as a specialization in the cohort.

    Prevents malformed ``Course.unit`` values that duplicate a specialization name from
    appearing as UNIT constellation children under a department.
    """
    if not unit_label or not spec_labels:
        return False
    u_strip = unit_label.strip().lower()
    u_cmp = _normalize_label_for_hierarchy_compare(unit_label)
    for spec in spec_labels:
        if spec.strip().lower() == u_strip:
            return True
        if u_cmp and _normalize_label_for_hierarchy_compare(spec) == u_cmp:
            return True
    return False


def _distinct_unit_labels_under_department(qs) -> list[str]:
    """Canonical UNIT children for a department scope — ``Course.unit`` only, never specializations."""
    spec_labels = _cohort_specialization_labels(qs)
    seen: set[str] = set()
    units: list[str] = []
    for raw in qs.values_list("unit", flat=True):
        label = str(raw or "").strip()
        if not label or label in seen:
            continue
        if _is_unit_label_specialization_collision(label, spec_labels):
            continue
        seen.add(label)
        units.append(label)
    return sorted(units)


def _distinct_specialization_labels_under_unit(qs, parent_unit: str) -> list[str]:
    """Canonical SPECIALIZATION children for a unit scope — ``Course.specialization`` only."""
    unit_label = (parent_unit or "").strip()
    u_strip = unit_label.lower()
    u_cmp = _normalize_label_for_hierarchy_compare(unit_label) if unit_label else ""
    seen: set[str] = set()
    specs: list[str] = []
    for raw in qs.values_list("specialization", flat=True):
        label = str(raw or "").strip()
        if not label or label in seen:
            continue
        if unit_label and label.strip().lower() == u_strip:
            continue
        if u_cmp and _normalize_label_for_hierarchy_compare(label) == u_cmp:
            continue
        seen.add(label)
        specs.append(label)
    return sorted(specs)


def _child_scopes_under(parent: LeadershipCourseScope) -> list[LeadershipCourseScope]:
    qs = get_course_queryset_for_scope(parent)
    if not qs.exists():
        return []
    st = parent.scope_type
    if st == LeadershipScopeType.GLOBAL:
        branches = sorted({str(b) for b in qs.values_list("branch", flat=True) if b})
        return [
            _scope_from_queryset(
                scope_type=LeadershipScopeType.BRANCH,
                branch=b,
                department=None,
                unit=None,
                specialization=None,
                display_label=f"Branch · {b}",
                warnings=[],
                qs=get_courses_for_branch(b),
            )
            for b in branches
        ]
    if st == LeadershipScopeType.BRANCH:
        b = (parent.branch or "").strip()
        depts = sorted({str(d).strip() for d in qs.values_list("department", flat=True) if d and str(d).strip()})
        return [
            _scope_from_queryset(
                scope_type=LeadershipScopeType.DEPARTMENT,
                branch=b,
                department=d,
                unit=None,
                specialization=None,
                display_label=f"Department · {d}",
                warnings=[],
                qs=get_courses_for_department(d, branch=b),
            )
            for d in depts
        ]
    if st == LeadershipScopeType.DEPARTMENT:
        b = (parent.branch or "").strip()
        dep = (parent.department or "").strip()
        units = _distinct_unit_labels_under_department(qs)
        return [
            _scope_from_queryset(
                scope_type=LeadershipScopeType.UNIT,
                branch=b or None,
                department=dep or None,
                unit=u,
                specialization=None,
                display_label=f"Unit · {u}",
                warnings=[],
                qs=get_courses_for_unit(u, department=dep or None, branch=b or None),
            )
            for u in units
        ]
    if st == LeadershipScopeType.UNIT:
        b = (parent.branch or "").strip()
        dep = (parent.department or "").strip()
        unit = (parent.unit or "").strip()
        specs = _distinct_specialization_labels_under_unit(qs, unit)
        return [
            _scope_from_queryset(
                scope_type=LeadershipScopeType.SPECIALIZATION,
                branch=b or None,
                department=dep or None,
                unit=unit or None,
                specialization=sp,
                display_label=f"Specialization · {sp}",
                warnings=[],
                qs=get_courses_for_specialization(
                    sp,
                    unit=unit or None,
                    department=dep or None,
                    branch=b or None,
                ),
            )
            for sp in specs
        ]
    return []


def _nav_query_for_child(ch: LeadershipCourseScope) -> str:
    q: dict[str, str] = {
        SCOPE_NODE_TYPE: str(ch.scope_type),
        SCOPE_NODE_KEY: _primary_key_for_scope(ch),
    }
    if ch.branch:
        q[SN_BRANCH] = str(ch.branch)
    if ch.department:
        q[SN_DEPARTMENT] = str(ch.department)
    if ch.unit:
        q[SN_UNIT] = str(ch.unit)
    return urlencode(q)


def _overview_url(query: dict[str, str] | None = None) -> str:
    base = reverse("observatory:overview")
    if not query:
        return base
    q = {k: v for k, v in query.items() if v}
    return f"{base}?{urlencode(q)}" if q else base


@dataclass
class ObservatoryParentConstellationLink:
    """One level up from the current active scope (parent dwarf navigation)."""

    href: str
    scope_label: str
    short_label: str
    muted_caption: str
    dwarf_visual_class: str


def build_parent_constellation_link(active: LeadershipCourseScope) -> ObservatoryParentConstellationLink | None:
    """
    Immediate parent in GLOBAL → BRANCH → DEPARTMENT → UNIT → SPECIALIZATION.
    Global home uses bare /observatory/; deeper scopes use GET params consistent with minis.
    """
    st = active.scope_type
    if st == LeadershipScopeType.NONE or st == LeadershipScopeType.GLOBAL:
        return None
    if st == LeadershipScopeType.BRANCH:
        home_clear = _overview_url(None)
        return ObservatoryParentConstellationLink(
            href=home_clear,
            scope_label="Global",
            short_label="Global",
            muted_caption="Return to role scope",
            dwarf_visual_class="observatory-mini-dwarf-visual observatory-mini-dwarf-visual--parent",
        )
    if st == LeadershipScopeType.DEPARTMENT:
        b = (active.branch or "").strip()
        if not b:
            return ObservatoryParentConstellationLink(
                href=_overview_url(None),
                scope_label="Global",
                short_label="Global",
                muted_caption="Return to role scope",
                dwarf_visual_class="observatory-mini-dwarf-visual observatory-mini-dwarf-visual--parent",
            )
        return ObservatoryParentConstellationLink(
            href=_overview_url(
                {SCOPE_NODE_TYPE: str(LeadershipScopeType.BRANCH), SCOPE_NODE_KEY: b}
            ),
            scope_label=f"Branch · {b}",
            short_label=b if len(b) <= 22 else b[:19] + "…",
            muted_caption="Parent scope",
            dwarf_visual_class="observatory-mini-dwarf-visual observatory-mini-dwarf-visual--parent",
        )
    if st == LeadershipScopeType.UNIT:
        dep = (active.department or "").strip()
        b = (active.branch or "").strip()
        if not dep:
            return ObservatoryParentConstellationLink(
                href=_overview_url(None),
                scope_label="Global",
                short_label="Global",
                muted_caption="Return to role scope",
                dwarf_visual_class="observatory-mini-dwarf-visual observatory-mini-dwarf-visual--parent",
            )
        q: dict[str, str] = {
            SCOPE_NODE_TYPE: str(LeadershipScopeType.DEPARTMENT),
            SCOPE_NODE_KEY: dep,
        }
        if b:
            q[SN_BRANCH] = b
        pk = dep
        sl = pk if len(pk) <= 22 else pk[:19] + "…"
        return ObservatoryParentConstellationLink(
            href=_overview_url(q),
            scope_label=f"Department · {dep}",
            short_label=sl,
            muted_caption="Parent scope",
            dwarf_visual_class="observatory-mini-dwarf-visual observatory-mini-dwarf-visual--parent",
        )
    if st == LeadershipScopeType.SPECIALIZATION:
        unit = (active.unit or "").strip()
        dep = (active.department or "").strip()
        b = (active.branch or "").strip()
        if not unit:
            return None
        q = {
            SCOPE_NODE_TYPE: str(LeadershipScopeType.UNIT),
            SCOPE_NODE_KEY: unit,
        }
        if b:
            q[SN_BRANCH] = b
        if dep:
            q[SN_DEPARTMENT] = dep
        pk = unit
        sl = pk if len(pk) <= 22 else pk[:19] + "…"
        return ObservatoryParentConstellationLink(
            href=_overview_url(q),
            scope_label=f"Unit · {unit}",
            short_label=sl,
            muted_caption="Parent scope",
            dwarf_visual_class="observatory-mini-dwarf-visual observatory-mini-dwarf-visual--parent",
        )
        return None


def parent_leadership_scope_for_observatory_ui(
    home: LeadershipCourseScope,
    active: LeadershipCourseScope,
) -> LeadershipCourseScope | None:
    """
    Parent cohort for the current active scope, aligned with ``build_parent_constellation_link``
    (Phase AI-6F parent dwarf AI status only; read-only).
    """
    st = active.scope_type
    if st in (LeadershipScopeType.NONE, LeadershipScopeType.GLOBAL):
        return None
    if st == LeadershipScopeType.BRANCH:
        if home.scope_type == LeadershipScopeType.GLOBAL:
            return home
        return None

    if st == LeadershipScopeType.DEPARTMENT:
        b = (active.branch or "").strip()
        dep = (active.department or "").strip()
        if not b:
            if home.scope_type == LeadershipScopeType.GLOBAL:
                return home
            return None
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.BRANCH,
            branch=b,
            department=None,
            unit=None,
            specialization=None,
            display_label=f"Branch · {b}",
            warnings=[],
            qs=get_courses_for_branch(b),
        )

    if st == LeadershipScopeType.UNIT:
        dep = (active.department or "").strip()
        b = (active.branch or "").strip()
        if not dep:
            if home.scope_type == LeadershipScopeType.GLOBAL:
                return home
            return None
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.DEPARTMENT,
            branch=b or None,
            department=dep,
            unit=None,
            specialization=None,
            display_label=f"Department · {dep}",
            warnings=[],
            qs=get_courses_for_department(dep, branch=b or None),
        )

    if st == LeadershipScopeType.SPECIALIZATION:
        unit = (active.unit or "").strip()
        dep = (active.department or "").strip()
        b = (active.branch or "").strip()
        if not unit:
            return None
        return _scope_from_queryset(
            scope_type=LeadershipScopeType.UNIT,
            branch=b or None,
            department=dep or None,
            unit=unit,
            specialization=None,
            display_label=f"Unit · {unit}",
            warnings=[],
            qs=get_courses_for_unit(unit, department=dep or None, branch=b or None),
        )
    return None


@dataclass
class ObservatoryConstellationMini:
    """One child scope node (mini dwarf target)."""

    scope: LeadershipCourseScope
    display_name: str
    short_label: str
    nav_query: str
    is_active: bool


SCOPE_RESET_NOTICE = (
    "Scope selection reset to your allowed Observatory view."
)

_SCOPE_TRAIL_ORDER = (
    LeadershipScopeType.GLOBAL,
    LeadershipScopeType.BRANCH,
    LeadershipScopeType.DEPARTMENT,
    LeadershipScopeType.UNIT,
    LeadershipScopeType.SPECIALIZATION,
)


def _scope_type_trail_rank(scope_type: LeadershipScopeType) -> int:
    try:
        return _SCOPE_TRAIL_ORDER.index(scope_type)
    except ValueError:
        return -1


def _trail_mid_label_from_active(
    active: LeadershipCourseScope, level_type: LeadershipScopeType
) -> str | None:
    """Labels for intermediate trail steps only (uses fields already on ``active``)."""
    b = (active.branch or "").strip()
    d = (active.department or "").strip()
    u = (active.unit or "").strip()
    sp = (active.specialization or "").strip()
    if level_type == LeadershipScopeType.BRANCH:
        return f"Branch · {b}" if b else None
    if level_type == LeadershipScopeType.DEPARTMENT:
        return f"Department · {d}" if d else None
    if level_type == LeadershipScopeType.UNIT:
        return f"Unit · {u}" if u else None
    if level_type == LeadershipScopeType.SPECIALIZATION:
        return f"Specialization · {sp}" if sp else None
    return None


@dataclass(frozen=True)
class ObservatoryScopeTrailItem:
    """One segment in the Observatory cosmic path (Phase 5D)."""

    label: str


def observatory_scope_trail_items(
    home: LeadershipCourseScope, active: LeadershipCourseScope
) -> tuple[ObservatoryScopeTrailItem, ...]:
    """
    Breadcrumb labels from role home through the resolved active scope.

    Only uses ``home`` / ``active`` display strings and dimensional fields already on
    ``active`` for intermediate steps — no guessing or cross-tenant leakage beyond
    what the constellation already resolved as valid.
    """
    if home.scope_type == LeadershipScopeType.NONE or active.scope_type == LeadershipScopeType.NONE:
        return ()
    if _scope_sig(home) == _scope_sig(active):
        return (ObservatoryScopeTrailItem(label=home.display_label),)
    hi = _scope_type_trail_rank(home.scope_type)
    ai = _scope_type_trail_rank(active.scope_type)
    if hi < 0 or ai < 0:
        return ()
    items: list[ObservatoryScopeTrailItem] = [ObservatoryScopeTrailItem(label=home.display_label)]
    if ai <= hi:
        if not items or items[-1].label != active.display_label:
            items.append(ObservatoryScopeTrailItem(label=active.display_label))
        return tuple(items)
    for idx in range(hi + 1, ai):
        lt = _SCOPE_TRAIL_ORDER[idx]
        mid = _trail_mid_label_from_active(active, lt)
        if mid and items[-1].label != mid:
            items.append(ObservatoryScopeTrailItem(label=mid))
    if items[-1].label != active.display_label:
        items.append(ObservatoryScopeTrailItem(label=active.display_label))
    return tuple(items)


@dataclass
class ObservatoryScopeConstellation:
    """Role home scope and current GET-resolved active scope + child mini targets."""

    home_scope: LeadershipCourseScope
    active_scope: LeadershipCourseScope
    minis: tuple[ObservatoryConstellationMini, ...]
    parent_nav: ObservatoryParentConstellationLink | None
    scope_get_redirect: str | None = None
    scope_reset_notice: str | None = None
    incoming_scope_query_accepted: bool = True
    scope_trail: tuple[ObservatoryScopeTrailItem, ...] = ()


def build_observatory_scope_constellation(
    user: AbstractBaseUser | None,
    get_params: Mapping[str, Any] | None,
    *,
    emit_scope_redirect: bool = False,
) -> ObservatoryScopeConstellation:
    """
    Resolve constellation. Invalid or out-of-scope GET params fall back to ``home_scope``.
    When ``emit_scope_redirect`` is True (Observatory overview GET), caller may redirect to
    ``scope_get_redirect`` to strip bad query strings from the URL.
    """
    home = resolve_leadership_course_scope(user)
    malformed = _scope_get_malformed(get_params)
    cand: LeadershipCourseScope | None = None
    if not malformed:
        cand = _build_candidate_from_get(get_params)
    cand_valid = _accept_candidate_for_observatory(home, cand) if cand is not None else False
    active = cand if cand_valid else home

    has_params = _has_any_scope_get_param(get_params)
    incoming_ok = True
    if has_params:
        incoming_ok = (not malformed) and cand_valid

    redirect_to: str | None = None
    notice: str | None = None
    if emit_scope_redirect and _has_any_scope_get_param(get_params) and (malformed or not cand_valid):
        redirect_to = observatory_home_overview_url(home)
        notice = SCOPE_RESET_NOTICE

    children = _child_scopes_under(active)
    minis: list[ObservatoryConstellationMini] = []
    for ch in children:
        minis.append(
            ObservatoryConstellationMini(
                scope=ch,
                display_name=ch.display_label,
                short_label=_short_label(ch),
                nav_query=_nav_query_for_child(ch),
                is_active=_scope_sig(ch) == _scope_sig(active),
            )
        )
    show_back = _scope_sig(active) != _scope_sig(home)
    parent_nav = build_parent_constellation_link(active) if show_back else None
    trail = observatory_scope_trail_items(home, active)
    return ObservatoryScopeConstellation(
        home_scope=home,
        active_scope=active,
        minis=tuple(minis),
        parent_nav=parent_nav,
        scope_get_redirect=redirect_to,
        scope_reset_notice=notice,
        incoming_scope_query_accepted=incoming_ok,
        scope_trail=trail,
    )


def _canonical_scope_query_for_home(home: LeadershipCourseScope) -> str:
    """Query portion of ``observatory_home_overview_url(home)`` (empty for global bare URL)."""
    url = observatory_home_overview_url(home)
    if "?" not in url:
        return ""
    return url.split("?", 1)[1]


def observatory_safe_post_redirect_query(
    user: AbstractBaseUser | None,
    get_params: Mapping[str, Any] | None,
) -> str:
    """
    Safe ``scope_node_*`` / ``sn_*`` query string for POST redirects (Phase 5C.1).
    Reuses ``build_observatory_scope_constellation`` validation; never echoes raw bad input.
    """
    if not get_params or not _has_any_scope_get_param(get_params):
        return ""
    c = build_observatory_scope_constellation(user, get_params, emit_scope_redirect=False)
    if not c.incoming_scope_query_accepted:
        return _canonical_scope_query_for_home(c.home_scope)
    if _scope_sig(c.active_scope) == _scope_sig(c.home_scope):
        return _canonical_scope_query_for_home(c.home_scope)
    return _nav_query_for_child(c.active_scope)


def merged_scope_params_from_request(request: Any) -> dict[str, str]:
    """Merge scope_node_* / sn_* from URL (GET) and form body (POST hidden fields)."""
    out: dict[str, str] = {}
    for k in (SCOPE_NODE_TYPE, SCOPE_NODE_KEY, SN_BRANCH, SN_DEPARTMENT, SN_UNIT):
        v = _first_str(request.GET, k)
        if not v:
            v = _first_str(request.POST, k)
        if v:
            out[k] = v
    return out


def observatory_scope_query_for_poll(get_params: Mapping[str, Any] | None) -> str:
    """Preserve scope GET params on HTMX/poll requests (sn_* + scope_node_* only)."""
    if not get_params:
        return ""
    keys = (SCOPE_NODE_TYPE, SCOPE_NODE_KEY, SN_BRANCH, SN_DEPARTMENT, SN_UNIT)
    parts: dict[str, str] = {}
    for k in keys:
        v = _first_str(get_params, k)
        if v:
            parts[k] = v
    return urlencode(parts) if parts else ""


def observatory_scope_hidden_fields(get_params: Mapping[str, Any] | None) -> list[tuple[str, str]]:
    """Hidden form fields to preserve scope on POST (e.g. Run Observatory Scan)."""
    if not get_params:
        return []
    keys = (SCOPE_NODE_TYPE, SCOPE_NODE_KEY, SN_BRANCH, SN_DEPARTMENT, SN_UNIT)
    out: list[tuple[str, str]] = []
    for k in keys:
        v = _first_str(get_params, k)
        if v:
            out.append((k, v))
    return out
