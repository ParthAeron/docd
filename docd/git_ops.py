"""Minimal git plumbing wrappers scoped to watched pathspecs."""

from __future__ import annotations

import subprocess
from pathlib import Path

from docd.security import is_valid_commit_sha, require_commit_sha, validate_watch_pattern


def _run_git(repo: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def head_commit(repo: Path) -> str:
    """Return full HEAD commit SHA."""
    return _run_git(repo, ["rev-parse", "HEAD"]).stdout.strip()


def commit_exists(repo: Path, rev: str) -> bool:
    """Return True if rev is a valid hex commit SHA present in local git history."""
    if not is_valid_commit_sha(rev):
        return False
    res = _run_git(repo, ["cat-file", "-e", f"{rev}^{{commit}}"], check=False)
    return res.returncode == 0


def is_ancestor(repo: Path, ancestor: str, descendant: str = "HEAD") -> bool:
    """Return True if ancestor commit is reachable from descendant."""
    require_commit_sha(ancestor)
    if descendant != "HEAD":
        require_commit_sha(descendant)
    res = _run_git(repo, ["merge-base", "--is-ancestor", ancestor, descendant], check=False)
    return res.returncode == 0


def tracked_files(repo: Path, watch: list[str] | None = None) -> list[str]:
    """Return git-tracked repo-relative paths, optionally scoped to watch pathspecs."""
    args = ["ls-files", "-z"]
    if watch:
        specs = _to_pathspecs(watch)
        if not specs:
            return []
        args.extend(["--", *specs])
    res = _run_git(repo, args)
    return [p for p in res.stdout.split("\0") if p]


def recent_commit_churn(repo: Path, limit: int = 200) -> dict[str, int]:
    """Return file -> touch count across the last `limit` commits."""
    counts: dict[str, int] = {}
    for files in recent_commits_files(repo, limit=limit):
        for path in files:
            counts[path] = counts.get(path, 0) + 1
    return counts


def recent_commits_files(repo: Path, limit: int = 500) -> list[list[str]]:
    """Return list of changed-file lists for the last `limit` commits."""
    marker = "__DOCD_COMMIT__"
    res = _run_git(
        repo,
        ["log", "--no-renames", "--name-only", f"--pretty=format:{marker}", f"-n{limit}", "--"],
        check=False,
    )
    if res.returncode != 0:
        return []
    commits: list[list[str]] = []
    current: list[str] | None = None
    for raw in res.stdout.splitlines():
        line = raw.strip()
        if line == marker:
            if current is not None:
                commits.append(current)
            current = []
        elif line and current is not None:
            current.append(line)
    if current is not None:
        commits.append(current)
    return commits


def _to_pathspecs(watch: list[str]) -> list[str]:
    """Convert watch patterns into safe git pathspecs (supporting globs without magic injection)."""
    specs: list[str] = []
    for raw in watch:
        try:
            cleaned = validate_watch_pattern(raw)
        except ValueError:
            continue
        if any(ch in cleaned for ch in "*?["):
            specs.append(f":(glob){cleaned}")
        else:
            specs.append(cleaned)
    return specs


def changed_paths_since(repo: Path, base_commit: str, watch: list[str]) -> list[str]:
    """Return repo-relative files matching watch that changed since base_commit (committed or working tree)."""
    require_commit_sha(base_commit)
    specs = _to_pathspecs(watch)
    if not specs:
        return []
    diff_res = _run_git(repo, ["diff", "--name-only", base_commit, "HEAD", "--", *specs], check=False)
    if diff_res.returncode != 0:
        raise RuntimeError(f"git diff failed for {base_commit}: {diff_res.stderr.strip()}")
    committed = [line.strip() for line in diff_res.stdout.splitlines() if line.strip()]

    dirty_res = _run_git(repo, ["status", "--porcelain", "--untracked-files=normal", "--", *specs], check=False)
    dirty = _parse_porcelain_paths(dirty_res.stdout)
    return sorted(set(committed + dirty))


def _parse_porcelain_paths(stdout: str) -> list[str]:
    """Extract repo-relative paths from `git status --porcelain` output."""
    paths: list[str] = []
    for line in stdout.splitlines():
        if len(line) < 4:
            continue
        raw = line[3:].strip()
        if " -> " in raw:
            raw = raw.split(" -> ", 1)[1].strip()
        paths.append(raw.strip('"'))
    return paths


def all_committed_changes_since(repo: Path, base_commit: str) -> list[str]:
    """Return all repo-relative files changed between base_commit and HEAD in one git call."""
    require_commit_sha(base_commit)
    res = _run_git(repo, ["diff", "--name-only", base_commit, "HEAD", "--"], check=False)
    if res.returncode != 0:
        raise RuntimeError(f"git diff failed for {base_commit}: {res.stderr.strip()}")
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def working_tree_dirty_paths(repo: Path, watch: list[str] | None = None) -> list[str]:
    """Return modified/untracked repo-relative paths, optionally scoped to watch pathspecs."""
    args = ["status", "--porcelain", "--untracked-files=normal"]
    if watch:
        specs = _to_pathspecs(watch)
        if not specs:
            return []
        args.extend(["--", *specs])
    res = _run_git(repo, args, check=False)
    return _parse_porcelain_paths(res.stdout)


def diff_for_paths(repo: Path, base_commit: str, watch: list[str], max_lines: int = 200) -> str:
    """Return bounded unified diff since base_commit for watched paths."""
    require_commit_sha(base_commit)
    specs = _to_pathspecs(watch)
    if not specs:
        return ""
    res = _run_git(repo, ["diff", base_commit, "HEAD", "--", *specs], check=False)
    lines = res.stdout.splitlines()
    if len(lines) > max_lines:
        omitted = len(lines) - max_lines
        return "\n".join([*lines[:max_lines], f"... ({omitted} more diff lines truncated)"])
    return "\n".join(lines)


def tracked_file_count(repo: Path) -> int:
    """Return number of git-tracked files using ls-files."""
    res = _run_git(repo, ["ls-files"])
    return sum(1 for _ in res.stdout.splitlines() if _)


def committed_file_text(repo: Path, rel_path: str, rev: str = "HEAD") -> str | None:
    """Return file text at rev, or None if not tracked at rev."""
    res = _run_git(repo, ["show", f"{rev}:{rel_path}"], check=False)
    if res.returncode != 0:
        return None
    return res.stdout

