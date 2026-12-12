"""CLI entrypoint for docd."""

from __future__ import annotations

import argparse
import json
import sys
import time
from importlib import resources
from pathlib import Path
from typing import Any

from docd.ab_eval import load_tasks, run_ab_suite
from docd.bootstrap import run_bootstrap
from docd.coverage import compute_coverage
from docd.git_ops import tracked_file_count
from docd.index import check_repo, query_context, stamp_cards
from docd.llm_runner import apply_bootstrap_llm, apply_sync_llm
from docd.mcp_server import run_stdio_server
from docd.store import (
    append_decision,
    init_store,
    lint_map,
    load_all_cards,
    load_decisions,
    sync_map,
)


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    for key, val in payload.items():
        if isinstance(val, (list, dict)):
            print(f"{key}: {json.dumps(val, indent=2)}")
        else:
            print(f"{key}: {val}")


def _install_harness(repo: Path) -> list[str]:
    """Install SKILL.md into .agents/skills/docd/ and idempotently wire AGENTS.md."""
    installed: list[str] = []
    skill_text = resources.files("docd.harness").joinpath("SKILL.md").read_text(encoding="utf-8")
    agents_snippet = resources.files("docd.harness").joinpath("AGENTS.md").read_text(encoding="utf-8")

    skill_dst = repo / ".agents" / "skills" / "docd" / "SKILL.md"
    skill_dst.parent.mkdir(parents=True, exist_ok=True)
    skill_dst.write_text(skill_text, encoding="utf-8")
    installed.append(str(skill_dst.relative_to(repo)))

    agents_dst = repo / "AGENTS.md"
    marker = "<!-- docd:harness -->"
    block = f"{marker}\n{agents_snippet.strip()}\n<!-- /docd:harness -->\n"
    if agents_dst.exists():
        existing = agents_dst.read_text(encoding="utf-8")
        if marker not in existing:
            agents_dst.write_text(existing.rstrip() + "\n\n" + block, encoding="utf-8")
            installed.append("AGENTS.md (appended)")
    else:
        agents_dst.write_text(block, encoding="utf-8")
        installed.append("AGENTS.md")
    return installed


def cmd_init(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    root = init_store(repo)
    payload: dict[str, Any] = {"initialized": str(root)}
    if args.with_harness:
        payload["harness_installed"] = _install_harness(repo)
    _emit(payload, args.json)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    repo = Path(args.repo).resolve()
    payload = check_repo(repo, include_diff=args.diff, no_dirty=args.no_dirty)
    payload["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    errors = payload["errors"]
    warnings = payload["warnings"]
    statuses = payload["cards"]
    stale_count = payload["stale_or_unverified"]
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"Checked {payload['cards_checked']} cards, {payload['decisions_checked']} decisions "
            f"in {payload['elapsed_ms']}ms (errors={len(errors)}, stale={stale_count}, warnings={len(warnings)})"
        )
        for err in errors:
            print(f"  ERROR: {err}")
        for warn in warnings:
            print(f"  WARN: {warn}")
        for st in statuses:
            extra = f" -> {st['changed_files']}" if st["changed_files"] else ""
            drift = f" ({st['drift_kind']})" if "drift_kind" in st else ""
            print(f"  [{st['status']}] {st['id']}{drift}{extra}")
            if "diff" in st and st["diff"]:
                print(st["diff"])
    return 1 if errors else 0


def cmd_query(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    repo = Path(args.repo).resolve()
    result = query_context(repo, args.query, limit=args.limit, no_dirty=args.no_dirty)
    result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"Query '{args.query}' ({result['elapsed_ms']}ms):")
    if result["decisions"]:
        print("Active Decisions:")
        for d in result["decisions"]:
            print(f"  - {d['id']} [{', '.join(d['scope'])}]: {d['rule']} (Why: {d['why']})")
    if result["cards"]:
        print("Cards:")
        for c in result["cards"]:
            st = c["freshness"]["status"]
            drift = f", {c['freshness']['drift_kind']}" if "drift_kind" in c["freshness"] else ""
            print(f"  - {c['id']} ({c['kind']}, {st}{drift}): {c['title']}")
            if c["freshness"]["changed_files"]:
                print(f"    Changed: {c['freshness']['changed_files']}")
    elif result["rg_fallback"]:
        print("No cards matched; rg hits:")
        for h in result["rg_fallback"]:
            print(f"  - {h['file']}:{h['line']} {h['text']}")
    else:
        print("No matching cards, decisions, or code hits.")
    return 0


def cmd_stamp(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    try:
        payload = stamp_cards(
            repo=repo,
            card_ids=args.card_ids,
            all_cards=args.all,
            track_sig=args.sig,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    _emit(payload, args.json)
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    dec = append_decision(
        repo=repo,
        scope=args.scope,
        rule=args.rule,
        why=args.why,
        supersedes=args.supersedes,
    )
    _emit({"id": dec.id, "scope": dec.scope, "supersedes": dec.supersedes}, args.json)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    repo = Path(args.repo).resolve()
    cards, _ = load_all_cards(repo)
    decisions, _ = load_decisions(repo)
    files = tracked_file_count(repo)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    _emit(
        {
            "tracked_files": files,
            "cards": len(cards),
            "decisions": len(decisions),
            "elapsed_ms": elapsed_ms,
        },
        args.json,
    )
    return 0


def cmd_map(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    if args.sync:
        map_path, count = sync_map(repo)
        _emit({"map": str(map_path), "cards_linked": count}, args.json)
        return 0
    cards, card_errors = load_all_cards(repo)
    map_errors, map_warnings = lint_map(repo, cards)
    _emit(
        {
            "cards": [{"id": c.id, "kind": c.kind, "title": c.title} for c in cards],
            "errors": [*card_errors, *map_errors],
            "warnings": map_warnings,
        },
        args.json,
    )
    return 1 if (card_errors or map_errors) else 0


def cmd_coverage(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    repo = Path(args.repo).resolve()
    report = compute_coverage(repo, commit_window=args.window, depth=args.depth, top_n=args.top)
    report["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(
        f"Coverage: {report['covered_files']}/{report['total_source_files']} files "
        f"({report['coverage_pct']}%) in {report['elapsed_ms']}ms"
    )
    if report["uncovered_modules"]:
        print(f"Top uncovered directories (churn window={report['commit_window']} commits):")
        for mod in report["uncovered_modules"]:
            print(
                f"  - {mod['directory']}: {mod['uncovered_files']} files, "
                f"{mod['recent_churn']} touches (e.g. {', '.join(mod['sample_files'][:3])})"
            )
    return 0


def cmd_bootstrap(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    repo = Path(args.repo).resolve()
    if args.apply:
        result = apply_bootstrap_llm(
            repo=repo,
            top_n=args.top,
            window=args.window,
            depth=args.depth,
            parse_budget=args.parse_budget,
            api_base=args.api_base,
            api_key=args.api_key,
            model=args.model,
        )
        result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        _emit(result, args.json)
        return 1 if result["check_errors"] else 0

    result = run_bootstrap(
        repo=repo,
        commit_window=args.window,
        depth=args.depth,
        top_n=args.top,
        parse_budget=args.parse_budget,
        update_map=args.update_map,
    )
    result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    print(
        f"Bootstrap scanned {result['total_source_files']} files "
        f"(AST={result['ast_parsed_files']}, commits={result['commits_scanned']}) "
        f"in {result['elapsed_ms']}ms"
    )
    if result["languages"]:
        langs = ", ".join(f"{l['language']}({l['files']})" for l in result["languages"][:5])
        print(f"Languages: {langs}")
    print(f"Top {len(result['candidates'])} uncovered card candidates:")
    for idx, c in enumerate(result["candidates"], start=1):
        syms = ", ".join(c["top_symbols"][:5]) or "-"
        coup = ", ".join(c["coupled_with"][:3]) or "-"
        print(
            f"  {idx}. {c['directory']} (score={c['score']}, files={c['file_count']}, "
            f"churn={c['recent_churn']}) -> card '{c['suggested_card']['id']}'"
        )
        print(f"     central={c['central_files'][:2]} | symbols=[{syms}] | coupled=[{coup}]")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    repo = Path(args.repo).resolve()
    if args.apply:
        result = apply_sync_llm(
            repo=repo,
            api_base=args.api_base,
            api_key=args.api_key,
            model=args.model,
        )
        result["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        _emit(result, args.json)
        return 1 if result["check_errors"] else 0

    chk = check_repo(repo, include_diff=True)
    stale = [c for c in chk["cards"] if c["status"] == "STALE"]
    payload = {
        "stale_cards": stale,
        "errors": chk["errors"],
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }
    _emit(payload, args.json)
    return 1 if chk["errors"] else 0


def cmd_mcp(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    run_stdio_server(repo)
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    suite_path = Path(args.suite).resolve()
    tasks = load_tasks(suite_path)
    report = run_ab_suite(
        tasks=tasks,
        mode=args.mode,
        api_base=args.api_base,
        api_key=args.api_key,
        model=args.model,
    )
    if args.out_dir:
        out = Path(args.out_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        (out / "ab-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        (out / "ab-scorecard.md").write_text(report["markdown"] + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(report["markdown"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="docd", description="Git-anchored repository documentation engine")
    sub = parser.add_subparsers(dest="command", required=True)

    for name, fn in [
        ("init", cmd_init),
        ("bootstrap", cmd_bootstrap),
        ("sync", cmd_sync),
        ("check", cmd_check),
        ("query", cmd_query),
        ("stamp", cmd_stamp),
        ("decide", cmd_decide),
        ("map", cmd_map),
        ("coverage", cmd_coverage),
        ("stats", cmd_stats),
        ("mcp", cmd_mcp),
        ("eval", cmd_eval),
    ]:
        p = sub.add_parser(name)
        p.add_argument("--repo", default=".", help="Repository path (default: cwd)")
        p.add_argument("--json", action="store_true", help="Emit JSON output")
        p.set_defaults(func=fn)

        if name == "init":
            p.add_argument("--with-harness", action="store_true", help="Install SKILL.md and AGENTS.md snippet")
        elif name == "bootstrap":
            p.add_argument("--window", type=int, default=500, help="Recent commits for churn & co-change mining")
            p.add_argument("--depth", type=int, default=2, help="Directory grouping depth")
            p.add_argument("--top", type=int, default=12, help="Max candidate subsystems to emit")
            p.add_argument("--parse-budget", type=int, default=1500, help="Max source files to AST-parse per pass")
            p.add_argument("--update-map", action="store_true", help="Refresh Topology section in MAP.md")
            p.add_argument("--apply", action="store_true", help="Draft top-N cards via headless OpenAI-compatible LLM")
            p.add_argument("--api-base", default=None, help="OpenAI-compatible base URL")
            p.add_argument("--api-key", default=None, help="API key (or DOCD_LLM_API_KEY / OPENAI_API_KEY)")
            p.add_argument("--model", default=None, help="Model name (or DOCD_LLM_MODEL)")
        elif name == "sync":
            p.add_argument("--apply", action="store_true", help="Patch STALE cards via headless OpenAI-compatible LLM")
            p.add_argument("--api-base", default=None, help="OpenAI-compatible base URL")
            p.add_argument("--api-key", default=None, help="API key (or DOCD_LLM_API_KEY / OPENAI_API_KEY)")
            p.add_argument("--model", default=None, help="Model name (or DOCD_LLM_MODEL)")
        elif name == "check":
            p.add_argument("--diff", action="store_true", help="Include bounded git diffs for stale cards")
            p.add_argument("--no-dirty", action="store_true", help="Skip working-tree status scan for speed")
        elif name == "query":
            p.add_argument("query", help="Search query or repo-relative file path")
            p.add_argument("--limit", type=int, default=5)
            p.add_argument("--no-dirty", action="store_true", help="Skip working-tree status scan for speed")
        elif name == "stamp":
            p.add_argument("card_ids", nargs="*", help="Card IDs to stamp to HEAD")
            p.add_argument("--all", action="store_true", help="Stamp all cards")
            p.add_argument("--sig", action="store_true", help="Record AST public-signature hash for drift classification")
        elif name == "decide":
            p.add_argument("--scope", nargs="+", required=True, help="Path globs this decision governs")
            p.add_argument("--rule", required=True, help="Constraint or decision rule")
            p.add_argument("--why", required=True, help="Rationale")
            p.add_argument("--supersedes", default=None, help="Prior decision ID being superseded")
        elif name == "map":
            p.add_argument("--sync", action="store_true", help="Update MAP.md ## Cards links from current cards")
        elif name == "coverage":
            p.add_argument("--window", type=int, default=200, help="Recent commits to inspect for churn")
            p.add_argument("--depth", type=int, default=2, help="Directory grouping depth")
            p.add_argument("--top", type=int, default=15, help="Max uncovered modules to display")
        elif name == "eval":
            p.add_argument("--suite", required=True, help="Path to A/B task suite JSON")
            p.add_argument("--mode", choices=["offline-replay", "live-llm"], default="offline-replay")
            p.add_argument("--out-dir", default=None, help="Directory to write ab-results.json and ab-scorecard.md")
            p.add_argument("--api-base", default=None, help="OpenAI-compatible base URL for live-llm mode")
            p.add_argument("--api-key", default=None, help="API key for live-llm mode")
            p.add_argument("--model", default=None, help="Model name for live-llm mode")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
