"""Security boundary validators: SHA format, path containment, watch sanitization, and URL checks."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse

SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
MAX_CARD_BYTES = 128 * 1024
MAX_FRONTMATTER_BYTES = 16 * 1024


def is_valid_commit_sha(rev: str | None) -> bool:
    """Return True if rev is a valid 7-40 hex git commit SHA (blocks option injection)."""
    return bool(rev and SHA_RE.match(rev))


def require_commit_sha(rev: str) -> str:
    """Validate rev as a hex commit SHA or raise ValueError."""
    if not is_valid_commit_sha(rev):
        raise ValueError(f"Invalid git commit SHA '{rev}'")
    return rev


def resolve_within_repo(repo: Path, target: Path) -> Path:
    """Resolve target and verify it stays strictly within repo root (blocks .. and symlink escapes)."""
    root = repo.resolve()
    resolved = target.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"Path '{target}' escapes repository root '{root}'")
    return resolved


def validate_watch_pattern(raw: str) -> str:
    """Validate and normalize a watch/scope pattern, rejecting path escapes and git pathspec magic."""
    pat = raw.strip().replace("\\", "/")
    if not pat:
        raise ValueError("Empty watch pattern")
    if pat.startswith(("/", "-", ":")):
        raise ValueError(f"Unsafe watch pattern '{raw}' (leading '/', '-', or ':' forbidden)")
    if ".." in pat.split("/"):
        raise ValueError(f"Unsafe watch pattern '{raw}' ('..' traversal forbidden)")
    return pat.lstrip("./") or "*"


def validate_http_url(url: str) -> str:
    """Ensure API base URL uses http(s) with an explicit host."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Unsafe or invalid API URL '{url}' (expected http:// or https://)")
    return url.strip().rstrip("/")
