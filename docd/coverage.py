"""Fast ignore-aware coverage and churn ranking across 100k+ tracked files."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from docd.git_ops import recent_commit_churn, tracked_files
from docd.store import load_all_cards, path_matches_patterns

IGNORED_DIRS = {
    ".docd",
    ".git",
    "node_modules",
    "dist",
    "build",
    "target",
    "vendor",
    ".venv",
    "venv",
    "__pycache__",
}
IGNORED_SUFFIXES = (".lock", ".min.js", ".min.css", ".map")
IGNORED_FILES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "Cargo.lock", "uv.lock"}
MAX_MAP_LINES = 80


def is_ignored_source(rel_path: str) -> bool:
    """Return True if path belongs to ignored vendor, cache, or lockfile noise."""
    norm = rel_path.replace("\\", "/")
    parts = norm.split("/")
    if any(p in IGNORED_DIRS for p in parts[:-1]) or parts[0] in IGNORED_DIRS:
        return True
    name = parts[-1]
    return name in IGNORED_FILES or name.endswith(IGNORED_SUFFIXES)


class WatchMatcher:
    """Pre-indexed matcher so coverage checks stay O(1)-prefix on large repos."""

    def __init__(self, patterns: list[str]) -> None:
        self.match_all = False
        self.dir_prefixes: set[str] = set()
        self.exact_files: set[str] = set()
        self.fallback_globs: list[str] = []

        for raw in patterns:
            pat = raw.replace("\\", "/").lstrip("./")
            if not pat:
                continue
            if pat in {"*", "**"}:
                self.match_all = True
                return
            if pat.endswith("/**") and not any(c in pat[:-3] for c in "*?["):
                self.dir_prefixes.add(pat[:-3].rstrip("/"))
            elif pat.endswith("/") and not any(c in pat for c in "*?["):
                self.dir_prefixes.add(pat.rstrip("/"))
            elif not any(c in pat for c in "*?["):
                self.dir_prefixes.add(pat.rstrip("/"))
                self.exact_files.add(pat)
            else:
                self.fallback_globs.append(pat)

    def matches(self, rel_path: str) -> bool:
        if self.match_all:
            return True
        norm = rel_path.replace("\\", "/").lstrip("./")
        if norm in self.exact_files:
            return True
        if self.dir_prefixes:
            idx = norm.find("/")
            while idx != -1:
                if norm[:idx] in self.dir_prefixes:
                    return True
                idx = norm.find("/", idx + 1)
        if self.fallback_globs:
            return path_matches_patterns(norm, self.fallback_globs)
        return False


def bucket_dir(rel_path: str, depth: int = 2) -> str:
    """Group rel_path into a directory bucket of at most `depth` path segments."""
    parts = rel_path.replace("\\", "/").split("/")
    if len(parts) == 1:
        return "."
    return "/".join(parts[: min(depth, len(parts) - 1)])


def compute_coverage(
    repo: Path,
    commit_window: int = 200,
    depth: int = 2,
    top_n: int = 15,
) -> dict[str, Any]:
    """Compute card coverage across tracked files and rank uncovered directories by churn."""
    cards, _ = load_all_cards(repo)
    patterns = [pat for c in cards for pat in c.watch]
    matcher = WatchMatcher(patterns)

    files = [f for f in tracked_files(repo) if not is_ignored_source(f)]
    churn = recent_commit_churn(repo, limit=commit_window)

    covered = 0
    uncovered_files: dict[str, list[str]] = defaultdict(list)
    uncovered_churn: dict[str, int] = defaultdict(int)

    for f in files:
        if matcher.matches(f):
            covered += 1
        else:
            bucket = bucket_dir(f, depth=depth)
            uncovered_files[bucket].append(f)
            uncovered_churn[bucket] += churn.get(f, 0)

    total = len(files)
    pct = round((covered / total) * 100, 2) if total else 100.0

    ranked = sorted(
        uncovered_files.keys(),
        key=lambda b: (uncovered_churn[b], len(uncovered_files[b])),
        reverse=True,
    )[:top_n]

    uncovered_modules = [
        {
            "directory": b,
            "uncovered_files": len(uncovered_files[b]),
            "recent_churn": uncovered_churn[b],
            "sample_files": sorted(uncovered_files[b])[:5],
        }
        for b in ranked
    ]

    return {
        "total_source_files": total,
        "covered_files": covered,
        "uncovered_files": total - covered,
        "coverage_pct": pct,
        "commit_window": commit_window,
        "uncovered_modules": uncovered_modules,
    }
