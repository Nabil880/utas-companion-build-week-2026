from pathlib import Path

p = Path("apps/advising/projection_rules_engine.py")
s = p.read_text(encoding="utf-8")
start = s.index("def generate_rules_first_projection(")
needle = '\n    result["candidate_summary"] = cs\n    return result\n'
end = s.index(needle, start) + len(needle)

replacement = '''def generate_rules_first_projection(
    *,
    student,
    settings,
    cfg: ProjectionEngineConfig,
    context: AdvisingEvaluationContext,
    evaluation_run,
    items_snapshot,
    projection_items_snapshot,
) -> dict[str, Any]:
    """Deprecated: active flow uses ``projection_engine_v2.generate_projection_engine_v2``."""
    from warnings import warn

    from apps.advising.projection_engine_v2 import generate_projection_engine_v2

    warn(
        "generate_rules_first_projection is deprecated; use projection_engine_v2.generate_projection_engine_v2",
        DeprecationWarning,
        stacklevel=2,
    )
    return generate_projection_engine_v2(
        student=student,
        settings=settings,
        cfg=cfg,
        context=context,
        evaluation_run=evaluation_run,
        items_snapshot=items_snapshot,
        projection_items_snapshot=projection_items_snapshot,
    )


'''

new_s = s[:start] + replacement + s[end:]
p.write_text(new_s, encoding="utf-8")
print("ok", len(s), "->", len(new_s))
