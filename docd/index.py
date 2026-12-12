"""SQLite FTS5 incremental cache and context query engine."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from docd.ast_graph import compute_signature_hash
from docd.git_ops import (
    all_committed_changes_since,
    commit_exists,
    committed_file_text,
    diff_for_paths,
    head_commit,
    is_ancestor,
    tracked_files,
    working_tree_dirty_paths,
)
from docd.store import (
    MAX_CARD_LINES,
    Card,
    Decision,
    docd_dir,
    lint_map,
    load_all_cards,
    load_decisions,
    path_matches_patterns,
    update_card_verified_commit,
    validate_markdown_links,
    verify_decisions_append_only,
)


def _db_path(repo: Path) -> Path:
    cache = docd_dir(repo) / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache / "index.db"


def _connect(db_file: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts USING fts5(
            id UNINDEXED,
            title,
            tags,
            watch,
            body,
            tokenize = "unicode61 tokenchars '_-./'"
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS decisions_fts USING fts5(
            id UNINDEXED,
            scope,
            rule,
            why,
            active UNINDEXED,
            tokenize = "unicode61 tokenchars '_-./'"
        );
        """
    )
    return conn


def _fingerprint(repo: Path) -> str:
    """Compute cheap mtime/size fingerprint across .docd markdown files."""
    root = docd_dir(repo)
    parts: list[str] = []
    for p in sorted([root / "decisions.md", *(root / "cards").glob("*.md")]):
        if p.exists():
            st = p.stat()
            parts.append(f"{p.name}:{st.st_mtime_ns}:{st.st_size}")
    return "|".join(parts)


def sync_index(repo: Path) -> tuple[sqlite3.Connection, list[Card], list[Decision]]:
    """Ensure SQLite FTS5 index matches current .docd markdown files."""
    cards, _ = load_all_cards(repo)
    decisions, _ = load_decisions(repo)
    fp = _fingerprint(repo)
    conn = _connect(_db_path(repo))

    row = conn.execute("SELECT value FROM meta WHERE key = 'fingerprint'").fetchone()
    if row is not None and row["value"] == fp:
        return conn, cards, decisions

    with conn:
        conn.execute("DELETE FROM cards_fts")
        conn.execute("DELETE FROM decisions_fts")
        for c in cards:
            conn.execute(
                "INSERT INTO cards_fts (id, title, tags, watch, body) VALUES (?, ?, ?, ?, ?)",
                (c.id, c.title, " ".join(c.tags), " ".join(c.watch), c.body),
            )
        for d in decisions:
            conn.execute(
                "INSERT INTO decisions_fts (id, scope, rule, why, active) VALUES (?, ?, ?, ?, ?)",
                (d.id, " ".join(d.scope), d.rule, d.why, "1" if d.active else "0"),
            )
        conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('fingerprint', ?)",
            (fp,),
        )
    return conn, cards, decisions


def batch_card_freshness(
    repo: Path,
    cards: list[Card],
    no_dirty: bool = False,
    scoped_dirty: bool = False,
) -> dict[str, dict[str, Any]]:
    """Compute git-verified freshness using batched diff and optional scoped/skipped dirty check."""
    if not cards:
        return {}

    head = head_commit(repo)
    if no_dirty:
        dirty: list[str] = []
    elif scoped_dirty:
        scoped_watch = [pat for c in cards for pat in c.watch]
        dirty = working_tree_dirty_paths(repo, watch=scoped_watch)
    else:
        dirty = working_tree_dirty_paths(repo)

    # Cache per unique verified_commit: None (missing) or (is_ancestor_of_head, changed_files)
    diffs_by_commit: dict[str, tuple[bool, list[str]] | None] = {}

    for c in cards:
        sha = c.verified_commit
        if not sha or sha in diffs_by_commit:
            continue
        if sha == head:
            diffs_by_commit[sha] = (True, [])
        elif not commit_exists(repo, sha):
            diffs_by_commit[sha] = None
        else:
            anc = is_ancestor(repo, sha, head)
            diffs_by_commit[sha] = (anc, all_committed_changes_since(repo, sha))

    results: dict[str, dict[str, Any]] = {}
    for c in cards:
        sha = c.verified_commit
        if not sha:
            results[c.id] = {"status": "UNVERIFIED", "changed_files": []}
            continue
        commit_info = diffs_by_commit[sha]
        if commit_info is None:
            results[c.id] = {
                "status": "UNKNOWN_COMMIT",
                "changed_files": [],
                "detail": f"Commit {sha} not present in local git history",
            }
            continue
        anc, committed = commit_info
        matched = sorted({p for p in (*committed, *dirty) if path_matches_patterns(p, c.watch)})
        if not anc:
            results[c.id] = {
                "status": "DIVERGED_BRANCH",
                "changed_files": matched,
                "detail": f"verified_commit {sha[:12]} is not an ancestor of HEAD; re-verify and stamp",
            }
        elif matched:
            entry: dict[str, Any] = {"status": "STALE", "changed_files": matched}
            if c.sig_hash:
                cur_sig = compute_signature_hash(repo, tracked_files(repo, watch=c.watch))
                if cur_sig is not None:
                    entry["drift_kind"] = (
                        "contract-unchanged" if cur_sig == c.sig_hash else "contract-changed"
                    )
            results[c.id] = entry
        else:
            results[c.id] = {"status": "FRESH", "changed_files": []}
    return results


def card_freshness(repo: Path, card: Card) -> dict[str, Any]:
    """Compute git-verified freshness status for one card."""
    return batch_card_freshness(repo, [card])[card.id]


def _fts_query_expr(raw: str) -> str:
    """Turn free text or file path into a safe FTS5 OR prefix query."""
    tokens = [tok.strip('"*():') for tok in raw.replace("/", " ").replace("\\", " ").split()]
    tokens = [t for t in tokens if len(t) >= 2]
    if not tokens:
        return ""
    escaped = ['"' + t.replace('"', "") + '"*' for t in tokens]
    return " OR ".join(escaped)


def _rg_fallback(repo: Path, term: str, limit: int = 8) -> list[dict[str, Any]]:
    """Run ripgrep fallback safely with fixed-strings and '--' separator."""
    res = subprocess.run(
        ["rg", "--json", "--max-count", "2", "--glob", "!.docd/**", "--fixed-strings", "--", term, str(repo)],
        capture_output=True,
        text=True,
        check=False,
    )
    hits: list[dict[str, Any]] = []
    for line in res.stdout.splitlines():
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if evt.get("type") == "match":
            data = evt["data"]
            hits.append(
                {
                    "file": data["path"]["text"],
                    "line": data["line_number"],
                    "text": data["lines"]["text"].strip()[:160],
                }
            )
            if len(hits) >= limit:
                break
    return hits


class RepoSession:
    """Warm persistent index session keeping SQLite connection and parsed metadata cached."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo.resolve()
        self._conn: sqlite3.Connection | None = None
        self._fp: str | None = None
        self._cards: list[Card] = []
        self._decisions: list[Decision] = []

    def _ensure_synced(self) -> tuple[sqlite3.Connection, list[Card], list[Decision]]:
        fp = _fingerprint(self.repo)
        if self._conn is not None and self._fp == fp:
            return self._conn, self._cards, self._decisions
        if self._conn is not None:
            self._conn.close()
        self._conn, self._cards, self._decisions = sync_index(self.repo)
        self._fp = fp
        return self._conn, self._cards, self._decisions

    def query(self, query_str: str, limit: int = 5, no_dirty: bool = False) -> dict[str, Any]:
        """Execute context query against the warm FTS5 index."""
        conn, cards, decisions = self._ensure_synced()
        return _execute_query(self.repo, conn, cards, decisions, query_str, limit=limit, no_dirty=no_dirty)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None


def _execute_query(
    repo: Path,
    conn: sqlite3.Connection,
    cards: list[Card],
    decisions: list[Decision],
    query_str: str,
    limit: int = 5,
    no_dirty: bool = False,
) -> dict[str, Any]:
    card_by_id = {c.id: c for c in cards}
    dec_by_id = {d.id: d for d in decisions}

    scores: dict[str, float] = {}
    for c in cards:
        if path_matches_patterns(query_str, c.watch):
            scores[c.id] = scores.get(c.id, 0.0) + 100.0

    expr = _fts_query_expr(query_str)
    if expr:
        rows = conn.execute(
            "SELECT id, bm25(cards_fts, 3.0, 2.5, 2.0, 1.0) AS rank "
            "FROM cards_fts WHERE cards_fts MATCH ? ORDER BY rank LIMIT ?",
            (expr, limit * 2),
        ).fetchall()
        for row in rows:
            cid = row["id"]
            scores[cid] = scores.get(cid, 0.0) + max(0.1, -float(row["rank"]))

    ranked_ids = sorted(scores, key=lambda cid: scores[cid], reverse=True)[:limit]
    ranked_cards = [card_by_id[cid] for cid in ranked_ids]
    fresh_map = batch_card_freshness(repo, ranked_cards, no_dirty=no_dirty, scoped_dirty=not no_dirty)
    matched_cards: list[dict[str, Any]] = []
    matched_watch_patterns: list[str] = []
    for card in ranked_cards:
        matched_watch_patterns.extend(card.watch)
        matched_cards.append(
            {
                "id": card.id,
                "title": card.title,
                "kind": card.kind,
                "watch": card.watch,
                "links": card.links,
                "freshness": fresh_map[card.id],
                "body": card.body.strip(),
            }
        )

    dec_ids: list[str] = []
    for d in decisions:
        if not d.active:
            continue
        if path_matches_patterns(query_str, d.scope):
            dec_ids.append(d.id)
        elif any(path_matches_patterns(w.rstrip("*"), d.scope) for w in matched_watch_patterns):
            dec_ids.append(d.id)

    if expr:
        drows = conn.execute(
            "SELECT id FROM decisions_fts WHERE active = '1' AND decisions_fts MATCH ? "
            "ORDER BY bm25(decisions_fts, 2.0, 2.0, 1.0) LIMIT ?",
            (expr, limit),
        ).fetchall()
        for r in drows:
            if r["id"] not in dec_ids:
                dec_ids.append(r["id"])

    matched_decisions = [
        {
            "id": dec_by_id[did].id,
            "scope": dec_by_id[did].scope,
            "rule": dec_by_id[did].rule,
            "why": dec_by_id[did].why,
        }
        for did in dec_ids
        if did in dec_by_id and dec_by_id[did].active
    ]

    rg_hits = _rg_fallback(repo, query_str) if not matched_cards else []
    return {
        "query": query_str,
        "cards": matched_cards,
        "decisions": matched_decisions,
        "rg_fallback": rg_hits,
    }


def query_context(repo: Path, query_str: str, limit: int = 5, no_dirty: bool = False) -> dict[str, Any]:
    """Retrieve ranked cards, freshness status, active scoped decisions, and optional rg hits."""
    session = RepoSession(repo)
    try:
        return session.query(query_str, limit=limit, no_dirty=no_dirty)
    finally:
        session.close()


def check_repo(repo: Path, include_diff: bool = False, no_dirty: bool = False) -> dict[str, Any]:
    """Validate cards, links, MAP.md, append-only decisions, and freshness across repo."""
    cards, card_errors = load_all_cards(repo)
    decisions, dec_errors = load_decisions(repo)
    prior_dec = committed_file_text(repo, ".docd/decisions.md")
    if prior_dec is not None:
        dec_errors.extend(verify_decisions_append_only(prior_dec, decisions))

    card_ids = {c.id for c in cards}
    dec_ids = {d.id for d in decisions}
    link_errors: list[str] = []
    warnings: list[str] = []

    map_errors, map_warnings = lint_map(repo, cards)
    link_errors.extend(map_errors)
    warnings.extend(map_warnings)

    fresh_map = batch_card_freshness(repo, cards, no_dirty=no_dirty)
    statuses: list[dict[str, Any]] = []
    stale_count = 0
    for c in cards:
        if c.line_count > MAX_CARD_LINES:
            warnings.append(f"{c.id}: {c.line_count} lines exceeds {MAX_CARD_LINES}-line atomic cap")
        for ref in c.links:
            if ref not in card_ids and ref not in dec_ids:
                link_errors.append(f"{c.id}: unknown link target '{ref}'")
        link_errors.extend(validate_markdown_links(repo, c.path))

        fresh = fresh_map[c.id]
        entry: dict[str, Any] = {
            "id": c.id,
            "status": fresh["status"],
            "changed_files": fresh.get("changed_files", []),
        }
        if "detail" in fresh:
            entry["detail"] = fresh["detail"]
        if "drift_kind" in fresh:
            entry["drift_kind"] = fresh["drift_kind"]
        if fresh["status"] in {"STALE", "UNVERIFIED", "UNKNOWN_COMMIT", "DIVERGED_BRANCH"}:
            stale_count += 1
            if include_diff and c.verified_commit and fresh["status"] in {"STALE", "DIVERGED_BRANCH"}:
                entry["diff"] = diff_for_paths(repo, c.verified_commit, c.watch)
        statuses.append(entry)

    return {
        "cards_checked": len(cards),
        "decisions_checked": len(decisions),
        "stale_or_unverified": stale_count,
        "errors": [*card_errors, *dec_errors, *link_errors],
        "warnings": warnings,
        "cards": statuses,
    }


def stamp_cards(
    repo: Path,
    card_ids: list[str] | None = None,
    all_cards: bool = False,
    track_sig: bool = False,
) -> dict[str, Any]:
    """Stamp specified (or all) cards to HEAD, optionally recording AST signature hash."""
    cards, card_errors = load_all_cards(repo)
    if card_errors:
        raise ValueError(f"Fix card errors before stamping: {card_errors}")
    by_id = {c.id: c for c in cards}
    requested = card_ids or []
    missing = [cid for cid in requested if cid not in by_id]
    if missing:
        raise ValueError(f"Unknown card IDs: {missing}")
    targets = list(by_id.values()) if all_cards else [by_id[cid] for cid in requested]
    sha = head_commit(repo)
    stamped: list[str] = []
    sig_tracked: list[str] = []
    for c in targets:
        sig = None
        if track_sig or c.sig_hash is not None:
            sig = compute_signature_hash(repo, tracked_files(repo, watch=c.watch))
            if sig is not None:
                sig_tracked.append(c.id)
        update_card_verified_commit(c, sha, sig_hash=sig)
        stamped.append(c.id)
    return {"stamped": stamped, "verified_commit": sha, "sig_tracked": sig_tracked}
