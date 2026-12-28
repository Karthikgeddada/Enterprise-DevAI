"""Unified diffs between a base project and the current files.

Used twice: the reviewer agent gets the per-file diffs on continue-runs
(focused review instead of re-reviewing the whole project), and the API
exposes them at GET /diff/{run_id} so the UI can show what a continue-run
actually changed. Pure difflib — no external dependencies.
"""
import difflib
from typing import Any

# Caps keep a pathological run (thousands of files, giant blobs) from
# producing a multi-megabyte payload.
MAX_DIFF_FILES = 100
MAX_DIFF_LINES = 2000


def _files_by_path(files: list[dict[str, Any]] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in files or []:
        path = str(f.get("path", "")).strip()
        if path:
            out[path] = str(f.get("content", ""))
    return out


def project_diff(base_files: list[dict[str, Any]] | None,
                 files: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Per-file unified diffs of `files` against `base_files`.

    Returns [{path, change: added|removed|modified, diff, additions,
    deletions}] sorted by path, capped at MAX_DIFF_FILES entries.
    Unchanged files are omitted.
    """
    base = _files_by_path(base_files)
    cur = _files_by_path(files)
    out: list[dict[str, Any]] = []
    for path in sorted(set(base) | set(cur)):
        if len(out) >= MAX_DIFF_FILES:
            break
        old, new = base.get(path), cur.get(path)
        if old == new:
            continue  # unchanged
        if old is None:
            change = "added"
        elif new is None:
            change = "removed"
        else:
            change = "modified"
        lines = list(difflib.unified_diff(
            (old or "").splitlines(), (new or "").splitlines(),
            fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="",
        ))
        additions = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
        deletions = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
        out.append({
            "path": path,
            "change": change,
            "diff": "\n".join(lines[:MAX_DIFF_LINES]),
            "additions": additions,
            "deletions": deletions,
        })
    return out
