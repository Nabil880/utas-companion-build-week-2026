"""Conservative merge of fragmented exam-duty rows sharing an exam index and session."""

from __future__ import annotations

from collections import defaultdict

from apps.exams_invigilation.models import PdfExtractionIssue
from apps.exams_invigilation.parser import ParseIssue, RowProcessorResult
from apps.exams_invigilation.parser.exam_index_tokens import extract_index_token


def _info(code: str, message: str, *, row_index=None) -> ParseIssue:
    return ParseIssue(
        severity=PdfExtractionIssue.SEVERITY_INFO,
        issue_code=code,
        message=message,
        row_index=row_index,
    )


def _completeness_score(duty: dict) -> int:
    score = 0
    if extract_index_token(duty.get("exam_index", "")):
        score += 10
    raw = duty.get("raw_row_json") or {}
    if raw.get("invigilator_1"):
        score += 5
    if raw.get("invigilator_2"):
        score += 3
    if duty.get("room_number"):
        score += 2
    if duty.get("course_title"):
        score += 1
    if duty.get("section"):
        score += 1
    return score


def _component_snapshot(duty: dict) -> dict:
    raw = duty.get("raw_row_json") or {}
    return {
        "source_row_index": duty.get("source_row_index"),
        "course_code": duty.get("course_code", ""),
        "course_title": duty.get("course_title", ""),
        "section": duty.get("section", ""),
        "room_number": duty.get("room_number", ""),
        "exam_index": duty.get("exam_index", ""),
        "invigilator_1": raw.get("invigilator_1", ""),
        "invigilator_2": raw.get("invigilator_2", ""),
        "row_kind": duty.get("row_kind", ""),
    }


def _rooms_compatible(room_a: str, room_b: str) -> bool:
    a = (room_a or "").strip().upper()
    b = (room_b or "").strip().upper()
    if not a or not b:
        return True
    return a == b


def _should_merge_fragments(primary: dict, fragment: dict) -> bool:
    if fragment.get("row_kind") in {"SPECIAL_SESSION_CHART_ONLY", "MERGED_FRAGMENT"}:
        return False
    if primary["source_row_index"] == fragment["source_row_index"]:
        return False
    if primary.get("session_key") != fragment.get("session_key"):
        return False
    if not _rooms_compatible(primary.get("room_number", ""), fragment.get("room_number", "")):
        return False
    idx_primary = extract_index_token(primary.get("exam_index", ""))
    idx_fragment = extract_index_token(fragment.get("exam_index", ""))
    if idx_primary and idx_fragment and idx_primary != idx_fragment:
        return False
    row_gap = abs(primary["source_row_index"] - fragment["source_row_index"])
    if row_gap > 4:
        return False
    if idx_primary and not idx_fragment:
        return True
    if idx_primary and idx_fragment and idx_primary == idx_fragment:
        return True
    return False


def merge_fragmented_duties(processor_result: RowProcessorResult) -> dict:
    """
    Merge duties that share exam_index + session (and compatible room) into one primary row.
    Fragment evidence is preserved in primary.raw_row_json['merged_components'].
    """
    stats = {
        "duplicate_indexes_before": 0,
        "duplicate_indexes_after": 0,
        "groups_merged": 0,
        "fragments_merged": 0,
        "merged_index_examples": [],
    }

    index_counts: dict[str, int] = defaultdict(int)
    for duty in processor_result.duties:
        token = extract_index_token(duty.get("exam_index", ""))
        if token and duty.get("row_kind") not in {"MERGED_FRAGMENT", "SPECIAL_SESSION_CHART_ONLY"}:
            index_counts[token] += 1
    stats["duplicate_indexes_before"] = sum(1 for count in index_counts.values() if count > 1)

    duties = [d for d in processor_result.duties if d.get("row_kind") != "MERGED_FRAGMENT"]
    by_session_index: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for duty in duties:
        token = extract_index_token(duty.get("exam_index", ""))
        session = duty.get("session_key", "")
        if token and session:
            by_session_index[(session, token)].append(duty)

    merged_row_indexes: set[int] = set()
    assignments_by_row: dict[int, list[dict]] = defaultdict(list)
    for assignment in processor_result.assignments:
        assignments_by_row[assignment["source_row_index"]].append(assignment)

    for (session, token), group in by_session_index.items():
        if len(group) <= 1:
            continue
        primary = max(group, key=_completeness_score)
        components: list[dict] = list((primary.get("raw_row_json") or {}).get("merged_components", []))
        merged_any = False
        for fragment in group:
            if fragment is primary:
                continue
            if not _should_merge_fragments(primary, fragment):
                continue
            components.append(_component_snapshot(fragment))
            fragment["row_kind"] = "MERGED_FRAGMENT"
            fragment["merged_into_row_index"] = primary["source_row_index"]
            merged_row_indexes.add(fragment["source_row_index"])
            merged_any = True
            stats["fragments_merged"] += 1
            for assignment in assignments_by_row.get(fragment["source_row_index"], []):
                assignment["merged_from_row_index"] = fragment["source_row_index"]
                assignment["source_row_index"] = primary["source_row_index"]
        if merged_any:
            primary.setdefault("raw_row_json", {})["merged_components"] = components
            primary["merge_group_size"] = len(components) + 1
            stats["groups_merged"] += 1
            if len(stats["merged_index_examples"]) < 8:
                stats["merged_index_examples"].append(
                    {"exam_index": token, "session_key": session, "primary_row": primary["source_row_index"], "fragments": len(components)}
                )

    # Attach unindexed session neighbours to indexed primary in the same session block.
    unindexed = [
        d
        for d in duties
        if d.get("row_kind") == "PRIMARY_EXAM_DUTY"
        and not extract_index_token(d.get("exam_index", ""))
        and d["source_row_index"] not in merged_row_indexes
    ]
    indexed_primaries = [
        d
        for d in duties
        if extract_index_token(d.get("exam_index", ""))
        and d.get("row_kind") not in {"MERGED_FRAGMENT", "SPECIAL_SESSION_CHART_ONLY"}
        and d["source_row_index"] not in merged_row_indexes
    ]
    for fragment in unindexed:
        session = fragment.get("session_key", "")
        neighbours = [
            p
            for p in indexed_primaries
            if p.get("session_key") == session and _should_merge_fragments(p, fragment)
        ]
        if not neighbours:
            continue
        primary = max(neighbours, key=_completeness_score)
        primary.setdefault("raw_row_json", {}).setdefault("merged_components", []).append(_component_snapshot(fragment))
        fragment["row_kind"] = "MERGED_FRAGMENT"
        fragment["merged_into_row_index"] = primary["source_row_index"]
        fragment["missing_index_class"] = "COURSE_COMPONENT"
        merged_row_indexes.add(fragment["source_row_index"])
        stats["fragments_merged"] += 1
        processor_result.issues.append(
            _info(
                "DUTY_FRAGMENT_MERGED",
                (
                    f"Row {fragment['source_row_index']} merged into primary duty "
                    f"{primary.get('exam_index')} at row {primary['source_row_index']}."
                ),
                row_index=fragment["source_row_index"],
            )
        )

    processor_result.duties = [d for d in processor_result.duties if d.get("row_kind") != "MERGED_FRAGMENT"]
    processor_result.assignments = [
        a for a in processor_result.assignments if a["source_row_index"] not in merged_row_indexes
    ]

    index_counts_after: dict[str, int] = defaultdict(int)
    for duty in processor_result.duties:
        token = extract_index_token(duty.get("exam_index", ""))
        if token and duty.get("row_kind") not in {"SPECIAL_SESSION_CHART_ONLY"}:
            index_counts_after[token] += 1
    stats["duplicate_indexes_after"] = sum(1 for count in index_counts_after.values() if count > 1)
    stats["merged_row_indexes"] = sorted(merged_row_indexes)
    return stats
