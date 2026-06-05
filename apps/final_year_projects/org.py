"""Unit / specialization / branch helpers (branch distinguishes same unit across campuses)."""


def normalize_unit(value: str) -> str:
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&"]:
        v = v.replace(ch, " ")
    for token in ["engineering", "unit", "department"]:
        v = v.replace(token, " ")
    return " ".join(v.split())


def normalize_specialization(value: str) -> str:
    if not value:
        return ""
    v = value.lower()
    for ch in [",", ".", "&", "/"]:
        v = v.replace(ch, " ")
    return " ".join(v.split())


def specializations_equivalent(a: str, b: str) -> bool:
    na = normalize_specialization(a or "")
    nb = normalize_specialization(b or "")
    if not na or not nb:
        return False
    return na == nb or na in nb or nb in na


def units_equivalent(unit_a: str, unit_b: str) -> bool:
    ua = normalize_unit(unit_a or "")
    ub = normalize_unit(unit_b or "")
    if not ua or not ub:
        return False
    return ua == ub or ua in ub or ub in ua
