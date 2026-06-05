"""
Load staff (lecturers) from YAML config. Username = email local part (before @).
Password for first login = 'code' from config; can be empty (first-time no password).
"""
import os
from pathlib import Path

from django.conf import settings


def _normalize_lecturer(raw):
    raw = raw or {}
    name = str(raw.get("name") or "").strip()
    email = str(raw.get("email") or "").strip()
    code = str(raw.get("code") or "").strip()
    return {
        "name": name,
        "email": email,
        "code": code,
        "unit": str(raw.get("unit") or "").strip(),
        "designation": str(raw.get("designation") or "").strip(),
        "branch": str(raw.get("branch") or "").strip(),
        "office": str(raw.get("office") or "").strip(),
        "extension": str(raw.get("extension") or "").strip(),
        "is_pc": bool(raw.get("is_pc", False)),
        "specialization": str(raw.get("specialization") or "").strip(),
    }


def get_staff_config_path():
    path = getattr(settings, "STAFF_CONFIG_PATH", "legacy/streamlit/config.yaml")
    if os.path.isabs(path):
        p = Path(path)
    else:
        p = Path(settings.BASE_DIR) / path
    if p.exists():
        return p
    # Fallback: config.yaml at project root
    root_config = Path(settings.BASE_DIR) / "config.yaml"
    if root_config.exists():
        return root_config
    return p


def load_staff_roster():
    """
    Load lecturers from YAML. Returns (list of normalized staff dicts, error_message).
    error_message is None on success.
    """
    try:
        import yaml
    except ImportError:
        return [], "PyYAML is not installed"
    path = get_staff_config_path()
    if not path.exists():
        return [], f"File not found: {path}"
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            cfg = yaml.safe_load(f)
    except yaml.YAMLError as e:
        return [], f"YAML error: {e}"
    except Exception as e:
        return [], str(e)
    if cfg is None:
        cfg = {}
    roster = cfg.get("lecturers") or []
    if not isinstance(roster, list):
        return [], "Config has no 'lecturers' list"
    out = []
    for it in roster:
        if isinstance(it, dict):
            n = _normalize_lecturer(it)
            if n.get("name") or n.get("email"):
                out.append(n)
    return out, None


def get_username_to_staff():
    """
    Map username (email local part) -> staff dict.
    Username = part before @ in email. First occurrence wins.
    """
    roster, _ = load_staff_roster()
    by_username = {}
    for s in roster:
        email = s.get("email", "").strip()
        if "@" in email:
            local = email.split("@", 1)[0].strip()
            if local and local not in by_username:
                by_username[local] = s
    return by_username


def get_staff_by_username(username):
    """Return staff dict for username (email local part) or None."""
    return get_username_to_staff().get((username or "").strip())
