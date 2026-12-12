"""Persistent stdio MCP server exposing docd tools over warm RepoSessions."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from docd.bootstrap import run_bootstrap
from docd.coverage import compute_coverage
from docd.index import RepoSession, check_repo, stamp_cards
from docd.store import append_decision, lint_map, load_all_cards, sync_map


def create_mcp_server(default_repo: Path) -> MCPServer:
    """Create configured MCPServer with persistent RepoSession caching per repo."""
    mcp = MCPServer("docd")
    sessions: dict[Path, RepoSession] = {}

    def _repo(repo: str | None) -> Path:
        return Path(repo).resolve() if repo else default_repo.resolve()

    def _session(repo: Path) -> RepoSession:
        sess = sessions.get(repo)
        if sess is None:
            sess = RepoSession(repo)
            sessions[repo] = sess
        return sess

    @mcp.tool()
    def docd_query(query: str, limit: int = 5, no_dirty: bool = False, repo: str | None = None) -> dict[str, Any]:
        """Query matching knowledge cards, active scoped decisions, and live freshness status."""
        t0 = time.perf_counter()
        target = _repo(repo)
        res = _session(target).query(query, limit=limit, no_dirty=no_dirty)
        res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return res

    @mcp.tool()
    def docd_check(include_diff: bool = False, no_dirty: bool = False, repo: str | None = None) -> dict[str, Any]:
        """Validate schemas, links, MAP.md, append-only decisions, and git freshness across cards."""
        t0 = time.perf_counter()
        res = check_repo(_repo(repo), include_diff=include_diff, no_dirty=no_dirty)
        res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return res

    @mcp.tool()
    def docd_coverage(window: int = 200, depth: int = 2, top: int = 15, repo: str | None = None) -> dict[str, Any]:
        """Report card coverage and uncovered directories ranked by recent git churn."""
        t0 = time.perf_counter()
        res = compute_coverage(_repo(repo), commit_window=window, depth=depth, top_n=top)
        res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return res

    @mcp.tool()
    def docd_bootstrap(
        window: int = 500,
        depth: int = 2,
        top: int = 12,
        parse_budget: int = 1500,
        update_map: bool = False,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Run deterministic polyglot Day-0 scan and return ranked subsystem card candidates."""
        t0 = time.perf_counter()
        res = run_bootstrap(
            _repo(repo),
            commit_window=window,
            depth=depth,
            top_n=top,
            parse_budget=parse_budget,
            update_map=update_map,
        )
        res["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        return res

    @mcp.tool()
    def docd_decide(
        scope: list[str],
        rule: str,
        why: str,
        supersedes: str | None = None,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Append an immutable architectural decision/guideline entry to .docd/decisions.md."""
        dec = append_decision(_repo(repo), scope=scope, rule=rule, why=why, supersedes=supersedes)
        return {"id": dec.id, "scope": dec.scope, "supersedes": dec.supersedes}

    @mcp.tool()
    def docd_stamp(
        card_ids: list[str] | None = None,
        all_cards: bool = False,
        track_sig: bool = False,
        repo: str | None = None,
    ) -> dict[str, Any]:
        """Stamp verified cards to HEAD, optionally recording AST signature hashes."""
        return stamp_cards(_repo(repo), card_ids=card_ids, all_cards=all_cards, track_sig=track_sig)

    @mcp.tool()
    def docd_map(sync: bool = False, repo: str | None = None) -> dict[str, Any]:
        """Inspect or sync .docd/MAP.md card links."""
        target = _repo(repo)
        if sync:
            map_path, count = sync_map(target)
            return {"map": str(map_path), "cards_linked": count}
        cards, card_errors = load_all_cards(target)
        map_errors, map_warnings = lint_map(target, cards)
        return {
            "cards": [{"id": c.id, "kind": c.kind, "title": c.title} for c in cards],
            "errors": [*card_errors, *map_errors],
            "warnings": map_warnings,
        }

    return mcp


def run_stdio_server(default_repo: Path) -> None:
    """Run persistent stdio MCP server until EOF."""
    server = create_mcp_server(default_repo)
    server.run(transport="stdio")
