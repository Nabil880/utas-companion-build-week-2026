"""Read-only git context collection for a Dev Control Tower run."""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .paths import REPO_ROOT

DEFAULT_MAX_DIFF_LINES = 500
RELEVANT_DIFF_PREFIXES = ("apps/", "templates/", "tests/", "agent_control/")


@dataclass
class GitContext:
    repo_root: str
    branch: str
    head_sha: str
    is_dirty: bool
    status_porcelain: list[str] = field(default_factory=list)
    changed_files: list[dict[str, str]] = field(default_factory=list)
    diff_stat: str = ""
    truncated_diff: str = ""
    untracked_files: list[str] = field(default_factory=list)
    collection_error: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _run_git(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=cwd or REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(args=["git", *args], returncode=127, stdout="", stderr="git executable not found")


def _git_ok(result: subprocess.CompletedProcess[str]) -> bool:
    return result.returncode == 0


def collect_git_context(*, max_diff_lines: int = DEFAULT_MAX_DIFF_LINES) -> GitContext:
    ctx = GitContext(repo_root=str(REPO_ROOT), branch="", head_sha="", is_dirty=False)

    top = _run_git(["rev-parse", "--show-toplevel"])
    if not _git_ok(top):
        ctx.collection_error = (top.stderr or top.stdout or "Not a git repository.").strip()
        return ctx

    branch = _run_git(["branch", "--show-current"])
    ctx.branch = (branch.stdout or "HEAD").strip() if _git_ok(branch) else "unknown"

    head = _run_git(["rev-parse", "HEAD"])
    ctx.head_sha = head.stdout.strip() if _git_ok(head) else "unknown"

    status = _run_git(["status", "--porcelain"])
    if _git_ok(status):
        lines = [ln for ln in status.stdout.splitlines() if ln.strip()]
        ctx.status_porcelain = lines
        ctx.is_dirty = bool(lines)

    name_status = _run_git(["diff", "--name-status", "HEAD"])
    if _git_ok(name_status):
        for line in name_status.stdout.splitlines():
            parts = line.split("\t", 1)
            if len(parts) == 2:
                ctx.changed_files.append({"status": parts[0].strip(), "path": parts[1].strip()})
            elif line.strip():
                ctx.changed_files.append({"status": "?", "path": line.strip()})

    staged = _run_git(["diff", "--name-status", "--cached", "HEAD"])
    if _git_ok(staged):
        seen = {item["path"] for item in ctx.changed_files}
        for line in staged.stdout.splitlines():
            parts = line.split("\t", 1)
            if len(parts) == 2 and parts[1].strip() not in seen:
                ctx.changed_files.append({"status": parts[0].strip(), "path": parts[1].strip()})

    untracked = _run_git(["ls-files", "--others", "--exclude-standard"])
    if _git_ok(untracked):
        ctx.untracked_files = [p.strip() for p in untracked.stdout.splitlines() if p.strip()]

    stat = _run_git(["diff", "HEAD", "--stat"])
    if _git_ok(stat):
        ctx.diff_stat = stat.stdout.strip()

    diff_paths = [
        item["path"]
        for item in ctx.changed_files
        if any(item["path"].replace("\\", "/").startswith(prefix) for prefix in RELEVANT_DIFF_PREFIXES)
    ]
    if diff_paths:
        diff = _run_git(["diff", "HEAD", "--", *diff_paths[:50]])
        if _git_ok(diff) and diff.stdout.strip():
            lines = diff.stdout.splitlines()
            if len(lines) > max_diff_lines:
                truncated = "\n".join(lines[:max_diff_lines])
                ctx.truncated_diff = truncated + f"\n\n... [truncated at {max_diff_lines} lines] ..."
            else:
                ctx.truncated_diff = diff.stdout

    return ctx


def write_git_context(run_dir: Path, ctx: GitContext) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    json_path = run_dir / "git_context.json"
    md_path = run_dir / "git_context.md"

    json_path.write_text(json.dumps(ctx.to_dict(), indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Git context",
        "",
        f"- **Repo root:** `{ctx.repo_root}`",
        f"- **Branch:** `{ctx.branch}`",
        f"- **HEAD:** `{ctx.head_sha}`",
        f"- **Working tree:** {'dirty' if ctx.is_dirty else 'clean'}",
        "",
    ]
    if ctx.collection_error:
        lines.extend(["## Collection error", "", ctx.collection_error, ""])
    lines.append("## Changed files")
    lines.append("")
    if ctx.changed_files:
        for item in ctx.changed_files:
            lines.append(f"- `{item['status']}` {item['path']}")
    else:
        lines.append("_No tracked changes vs HEAD._")
    lines.extend(["", "## Untracked files (respecting .gitignore)", ""])
    if ctx.untracked_files:
        for path in ctx.untracked_files:
            lines.append(f"- `{path}`")
    else:
        lines.append("_None._")
    lines.extend(["", "## Diff stat", ""])
    lines.append("```")
    lines.append(ctx.diff_stat or "(empty)")
    lines.append("```")
    if ctx.truncated_diff:
        lines.extend(["", "## Truncated diff (relevant paths)", ""])
        lines.append("```diff")
        lines.append(ctx.truncated_diff)
        lines.append("```")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_git_context(run_dir: Path) -> GitContext | None:
    json_path = run_dir / "git_context.json"
    if not json_path.is_file():
        return None
    data = json.loads(json_path.read_text(encoding="utf-8"))
    return GitContext(**data)


def changed_paths(ctx: GitContext | None) -> list[str]:
    if ctx is None:
        return []
    paths = [item["path"].replace("\\", "/") for item in ctx.changed_files]
    paths.extend(p.replace("\\", "/") for p in ctx.untracked_files)
    return paths


def migration_paths(paths: list[str]) -> list[str]:
    return [
        p
        for p in paths
        if "/migrations/" in p and p.endswith(".py") and not p.endswith("__init__.py")
    ]


def app_packages(paths: list[str]) -> set[str]:
    apps: set[str] = set()
    for path in paths:
        normalized = path.replace("\\", "/")
        if normalized.startswith("apps/"):
            parts = normalized.split("/")
            if len(parts) >= 2 and parts[1]:
                apps.add(parts[1])
    return apps
