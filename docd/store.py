"""Markdown card and append-only decision store for docd."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from docd.security import (
    MAX_CARD_BYTES,
    MAX_FRONTMATTER_BYTES,
    is_valid_commit_sha,
    resolve_within_repo,
    validate_watch_pattern,
)

VALID_KINDS = {"flow", "boundary", "invariant", "runbook"}
ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DECISION_HEADER_RE = re.compile(
    r"^##\s+(D-\d{3,})\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*scope:\s*(.+?)\s*$"
)
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
MAX_CARD_LINES = 150


@dataclass(slots=True)
class Card:
    """A single scoped knowledge card."""

    id: str
    title: str
    kind: str
    watch: list[str]
    verified_commit: str | None
    links: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    sig_hash: str | None = None
    body: str = ""
    path: Path = field(default_factory=Path)
    line_count: int = 0


@dataclass(slots=True)
class Decision:
    """An immutable append-only architectural decision or guideline."""

    id: str
    created: str
    scope: list[str]
    rule: str
    why: str
    supersedes: str | None = None
    active: bool = True


def docd_dir(repo: Path) -> Path:
    """Return the .docd directory inside repo."""
    return repo / ".docd"


def init_store(repo: Path) -> Path:
    """Initialize .docd directory skeleton if missing."""
    root = docd_dir(repo)
    cards = root / "cards"
    cards.mkdir(parents=True, exist_ok=True)

    gitignore = root / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(".cache/\n", encoding="utf-8")

    map_file = root / "MAP.md"
    if not map_file.exists():
        map_file.write_text(
            "# System Map\n\n"
            "> Keep this router concise (~50 lines): domains, entrypoints, and links to `.docd/cards/*.md`.\n\n"
            "## Cards\n\n"
            "<!-- Add one bullet per domain/flow card -->\n",
            encoding="utf-8",
        )

    decisions_file = root / "decisions.md"
    if not decisions_file.exists():
        decisions_file.write_text(
            "# Decisions & Guidelines (Append-Only)\n\n"
            "> Never edit existing entries. Use `docd decide` to append or supersede.\n\n",
            encoding="utf-8",
        )
    return root


def _split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter and markdown body."""
    if not raw.startswith("---\n") and not raw.startswith("---\r\n"):
        raise ValueError("Missing YAML frontmatter opening '---'")
    lines = raw.splitlines(keepends=True)
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        raise ValueError("Missing YAML frontmatter closing '---'")
    fm_text = "".join(lines[1:end_idx])
    if len(fm_text.encode("utf-8")) > MAX_FRONTMATTER_BYTES:
        raise ValueError(f"YAML frontmatter exceeds {MAX_FRONTMATTER_BYTES} bytes")
    body = "".join(lines[end_idx + 1 :]).lstrip("\r\n")
    meta = yaml.safe_load(fm_text)
    if not isinstance(meta, dict):
        raise ValueError("YAML frontmatter must parse to a mapping")
    return meta, body


def load_card(path: Path) -> Card:
    """Load and structurally parse one card markdown file."""
    if path.stat().st_size > MAX_CARD_BYTES:
        raise ValueError(f"{path.name}: exceeds {MAX_CARD_BYTES}-byte max card size")
    raw = path.read_text(encoding="utf-8")
    meta, body = _split_frontmatter(raw)

    card_id = meta.get("id")
    if not isinstance(card_id, str) or not ID_PATTERN.match(card_id):
        raise ValueError(f"{path.name}: 'id' must match ^[a-z0-9]+(-[a-z0-9]+)*$")
    if card_id != path.stem:
        raise ValueError(f"{path.name}: frontmatter id '{card_id}' != filename stem '{path.stem}'")

    title = meta.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError(f"{path.name}: 'title' must be a non-empty string")

    kind = meta.get("kind")
    if kind not in VALID_KINDS:
        raise ValueError(f"{path.name}: 'kind' must be one of {sorted(VALID_KINDS)}")

    watch = meta.get("watch")
    if not isinstance(watch, list) or not watch or not all(isinstance(w, str) and w.strip() for w in watch):
        raise ValueError(f"{path.name}: 'watch' must be a non-empty list of pathspecs")
    clean_watch = [validate_watch_pattern(w) for w in watch]

    verified = meta.get("verified_commit")
    if verified is not None and not isinstance(verified, str):
        raise ValueError(f"{path.name}: 'verified_commit' must be a commit string or null")
    clean_verified = verified.strip() if isinstance(verified, str) and verified.strip() else None
    if clean_verified is not None and not is_valid_commit_sha(clean_verified):
        raise ValueError(f"{path.name}: 'verified_commit' must be a 7-40 char hex git SHA or null")

    links = meta.get("links") or []
    tags = meta.get("tags") or []
    sig_hash = meta.get("sig_hash")
    if sig_hash is not None and not isinstance(sig_hash, str):
        raise ValueError(f"{path.name}: 'sig_hash' must be a string or null")
    if not isinstance(links, list) or not all(isinstance(x, str) for x in links):
        raise ValueError(f"{path.name}: 'links' must be a list of strings")
    if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
        raise ValueError(f"{path.name}: 'tags' must be a list of strings")

    return Card(
        id=card_id,
        title=title.strip(),
        kind=kind,
        watch=clean_watch,
        verified_commit=clean_verified,
        links=[x.strip() for x in links],
        tags=[x.strip() for x in tags],
        sig_hash=sig_hash.strip() if isinstance(sig_hash, str) and sig_hash.strip() else None,
        body=body,
        path=path,
        line_count=len(raw.splitlines()),
    )


def load_all_cards(repo: Path) -> tuple[list[Card], list[str]]:
    """Load all cards under .docd/cards/*.md, returning (cards, parse_errors)."""
    cards_dir = docd_dir(repo) / "cards"
    if not cards_dir.exists():
        return [], []
    cards: list[Card] = []
    errors: list[str] = []
    for path in sorted(cards_dir.glob("*.md")):
        try:
            cards.append(load_card(path))
        except Exception as exc:  # noqa: BLE001 - report per-file validation errors cleanly
            errors.append(f"{path.relative_to(repo)}: {exc}")
    return cards, errors


def update_card_verified_commit(card: Card, commit_sha: str, sig_hash: str | None = None) -> None:
    """Update verified_commit (and optional sig_hash) in a card's YAML frontmatter."""
    raw = card.path.read_text(encoding="utf-8")
    meta, body = _split_frontmatter(raw)
    meta["verified_commit"] = commit_sha
    if sig_hash is not None:
        meta["sig_hash"] = sig_hash
        card.sig_hash = sig_hash
    dumped = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    card.path.write_text(f"---\n{dumped}\n---\n\n{body}", encoding="utf-8")
    card.verified_commit = commit_sha


def parse_decisions_text(text: str) -> list[Decision]:
    """Parse decision entries from raw markdown text."""
    decisions: list[Decision] = []
    current: dict[str, Any] | None = None

    def flush() -> None:
        if current is None:
            return
        decisions.append(
            Decision(
                id=current["id"],
                created=current["created"],
                scope=current["scope"],
                rule=current["rule"],
                why=current["why"],
                supersedes=current["supersedes"],
            )
        )

    for line in text.splitlines():
        m = DECISION_HEADER_RE.match(line)
        if m:
            flush()
            raw_scope = [s.strip() for s in m.group(3).split(",") if s.strip()]
            current = {
                "id": m.group(1),
                "created": m.group(2),
                "scope": raw_scope or ["*"],
                "rule": "",
                "why": "",
                "supersedes": None,
            }
            continue
        if current is None:
            continue
        stripped = line.strip()
        if stripped.startswith("- **Rule:**"):
            current["rule"] = stripped.removeprefix("- **Rule:**").strip()
        elif stripped.startswith("- **Why:**"):
            current["why"] = stripped.removeprefix("- **Why:**").strip()
        elif stripped.startswith("- **Supersedes:**"):
            val = stripped.removeprefix("- **Supersedes:**").strip()
            current["supersedes"] = None if val.lower() in {"", "none", "null"} else val

    flush()
    return decisions


def load_decisions(repo: Path) -> tuple[list[Decision], list[str]]:
    """Parse append-only decisions.md and compute active status via supersedes chain."""
    dec_path = docd_dir(repo) / "decisions.md"
    if not dec_path.exists():
        return [], []

    decisions = parse_decisions_text(dec_path.read_text(encoding="utf-8"))
    errors: list[str] = []
    seen: set[str] = set()
    superseded_ids: set[str] = set()
    for d in decisions:
        if not d.rule:
            errors.append(f"{d.id}: missing '- **Rule:**'")
        if not d.why:
            errors.append(f"{d.id}: missing '- **Why:**'")
        if d.id in seen:
            errors.append(f"Duplicate decision ID: {d.id}")
        seen.add(d.id)
        if d.supersedes:
            superseded_ids.add(d.supersedes)

    for d in decisions:
        if d.supersedes and d.supersedes not in seen:
            errors.append(f"{d.id}: supersedes unknown decision '{d.supersedes}'")
        if d.id in superseded_ids:
            d.active = False

    return decisions, errors


def verify_decisions_append_only(prior_text: str, current_decisions: list[Decision]) -> list[str]:
    """Verify prior committed decisions were not mutated or deleted."""
    prior = parse_decisions_text(prior_text)
    by_id = {d.id: d for d in current_decisions}
    errors: list[str] = []
    for old in prior:
        cur = by_id.get(old.id)
        if cur is None:
            errors.append(f"decisions.md: prior decision {old.id} was deleted")
            continue
        if (cur.created, cur.scope, cur.rule, cur.why, cur.supersedes) != (
            old.created,
            old.scope,
            old.rule,
            old.why,
            old.supersedes,
        ):
            errors.append(f"decisions.md: prior decision {old.id} was mutated (must be append-only)")
    return errors


def append_decision(
    repo: Path,
    scope: list[str],
    rule: str,
    why: str,
    supersedes: str | None = None,
    created: str | None = None,
) -> Decision:
    """Append a new immutable decision entry to .docd/decisions.md."""
    init_store(repo)
    decisions, errors = load_decisions(repo)
    if errors:
        raise ValueError(f"Cannot append while decisions.md has errors: {errors}")

    existing_ids = {d.id for d in decisions}
    if supersedes and supersedes not in existing_ids:
        raise ValueError(f"Cannot supersede unknown decision '{supersedes}'")

    max_num = max((int(d.id.split("-")[1]) for d in decisions), default=0)
    next_id = f"D-{max_num + 1:03d}"
    stamp = created or date.today().isoformat()
    clean_scope = [s.strip() for s in scope if s.strip()] or ["*"]

    block = (
        f"## {next_id} | {stamp} | scope: {', '.join(clean_scope)}\n"
        f"- **Rule:** {rule.strip()}\n"
        f"- **Why:** {why.strip()}\n"
        f"- **Supersedes:** {supersedes or 'none'}\n\n"
    )
    dec_path = docd_dir(repo) / "decisions.md"
    with dec_path.open("a", encoding="utf-8") as fh:
        fh.write(block)

    return Decision(
        id=next_id,
        created=stamp,
        scope=clean_scope,
        rule=rule.strip(),
        why=why.strip(),
        supersedes=supersedes,
        active=True,
    )


def validate_markdown_links(repo: Path, md_path: Path) -> list[str]:
    """Verify relative markdown links inside md_path resolve on disk (outside fenced code)."""
    broken: list[str] = []
    in_fence = False
    for lineno, line in enumerate(md_path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for target in MD_LINK_RE.findall(line):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            try:
                resolved = resolve_within_repo(repo, md_path.parent / target)
            except ValueError:
                broken.append(f"{md_path.relative_to(repo)}:{lineno}: link '{target}' escapes repository root")
                continue
            if not resolved.exists():
                broken.append(f"{md_path.relative_to(repo)}:{lineno}: broken link '{target}'")
    return broken


def path_matches_patterns(rel_path: str, patterns: list[str]) -> bool:
    """Return True if a repo-relative path matches any watch/scope pattern."""
    norm = rel_path.replace("\\", "/").lstrip("./")
    for raw in patterns:
        pat = raw.replace("\\", "/").lstrip("./")
        if pat == "*" or pat == "**":
            return True
        if pat.endswith("/") and norm.startswith(pat):
            return True
        if not any(ch in pat for ch in "*?["):
            if norm == pat or norm.startswith(pat.rstrip("/") + "/"):
                return True
        if fnmatch.fnmatch(norm, pat):
            return True
    return False


def lint_map(repo: Path, cards: list[Card], max_lines: int = 80) -> tuple[list[str], list[str]]:
    """Verify MAP.md exists, stays concise, and references all cards. Returns (errors, warnings)."""
    map_path = docd_dir(repo) / "MAP.md"
    if not map_path.exists():
        return [], ["MAP.md is missing (run `docd map --sync`)"]

    errors = validate_markdown_links(repo, map_path)
    warnings: list[str] = []
    text = map_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if len(lines) > max_lines:
        warnings.append(f"MAP.md: {len(lines)} lines exceeds {max_lines}-line router cap")

    linked_targets = set(MD_LINK_RE.findall(text))
    for c in cards:
        expected = f"cards/{c.id}.md"
        if expected not in linked_targets and f"./{expected}" not in linked_targets:
            warnings.append(f"MAP.md: card '{c.id}' is not linked (run `docd map --sync`)")
    return errors, warnings


def sync_map(repo: Path) -> tuple[Path, int]:
    """Update the `## Cards` section of .docd/MAP.md from current cards while keeping header prose."""
    init_store(repo)
    cards, card_errors = load_all_cards(repo)
    if card_errors:
        raise ValueError(f"Fix card errors before syncing MAP.md: {card_errors}")

    map_path = docd_dir(repo) / "MAP.md"
    existing = map_path.read_text(encoding="utf-8")
    marker = "## Cards"
    if marker in existing:
        prefix = existing.split(marker, 1)[0].rstrip()
    else:
        prefix = existing.rstrip()

    bullets = [
        f"- [{c.id}](cards/{c.id}.md) (`{c.kind}`) — {c.title}"
        for c in sorted(cards, key=lambda x: (x.kind, x.id))
    ]
    cards_body = "\n".join(bullets) if bullets else "<!-- Add one bullet per domain/flow card -->"
    map_path.write_text(f"{prefix}\n\n{marker}\n\n{cards_body}\n", encoding="utf-8")
    return map_path, len(cards)
