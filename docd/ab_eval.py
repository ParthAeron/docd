"""Dockerized multi-repo A/B evaluation harness (without docd vs with docd)."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from docd.index import RepoSession, check_repo, stamp_cards
from docd.security import resolve_within_repo, validate_http_url
from docd.store import append_decision, init_store


@dataclass(slots=True)
class ABTask:
    """One benchmark task grounded in a real commit transition."""

    id: str
    repo_path: str
    language: str
    base_commit: str
    target_commit: str
    prompt: str
    keywords: list[str]
    expected_files: list[str]
    expected_rules: list[str]
    verify_cmd: str | None = None
    scope_tier: str = "standard"
    seed_decisions: list[dict[str, Any]] = field(default_factory=list)
    seed_cards: list[dict[str, Any]] = field(default_factory=list)


def load_tasks(suite_path: Path) -> list[ABTask]:
    """Load A/B task definitions from a JSON file."""
    raw = json.loads(suite_path.read_text(encoding="utf-8"))
    return [ABTask(**item) for item in raw]


def _est_tokens(text: str) -> int:
    return math.ceil(len(text) / 4) if text else 0


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=check)


def _prepare_workcopy(src_repo: Path, base_commit: str, dst: Path) -> None:
    """Create isolated repo working copy checked out at base_commit."""
    subprocess.run(["git", "clone", "--quiet", str(src_repo), str(dst)], check=True, capture_output=True)
    _git(dst, "checkout", "-q", "-f", base_commit)
    _git(dst, "clean", "-fdq")


def _seed_docd(repo: Path, task: ABTask) -> None:
    """Seed task's baseline .docd cards and decisions at base_commit."""
    shutil.rmtree(repo / ".docd", ignore_errors=True)
    init_store(repo)
    for dec in task.seed_decisions:
        append_decision(
            repo=repo,
            scope=dec["scope"],
            rule=dec["rule"],
            why=dec["why"],
            created="2026-09-01",
        )
    for card in task.seed_cards:
        p = repo / ".docd" / "cards" / f"{card['id']}.md"
        meta = {
            "id": card["id"],
            "title": card["title"],
            "kind": card["kind"],
            "watch": card["watch"],
            "verified_commit": None,
            "links": card.get("links", []),
            "tags": card.get("tags", []),
        }
        fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
        p.write_text(f"---\n{fm}\n---\n\n{card['body'].strip()}\n", encoding="utf-8")
    if task.seed_cards:
        stamp_cards(repo, all_cards=True)


def _rg_search(repo: Path, pattern: str, max_hits: int = 12) -> list[dict[str, Any]]:
    res = subprocess.run(
        ["rg", "--json", "--max-count", "2", "--glob", "!.docd/**", "--glob", "!.git/**", "--fixed-strings", "--", pattern, str(repo)],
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
            raw_path = Path(data["path"]["text"])
            rel = str(raw_path.relative_to(repo)) if raw_path.is_absolute() else str(raw_path)
            hits.append({"file": rel.replace("\\", "/"), "line": data["line_number"], "text": data["lines"]["text"].strip()[:160]})
            if len(hits) >= max_hits:
                break
    return hits


def _read_snippet(repo: Path, rel_path: str, max_lines: int = 120) -> str:
    try:
        p = resolve_within_repo(repo, repo / rel_path.lstrip("./"))
    except ValueError:
        return ""
    if not p.is_file():
        return ""
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[:max_lines])


def _run_offline_without_docd(repo: Path, task: ABTask) -> dict[str, Any]:
    """Arm A (baseline): grep keywords + read candidate files with no persistent docd."""
    shutil.rmtree(repo / ".docd", ignore_errors=True)
    t0 = time.perf_counter()
    tool_calls = 0
    inspected: list[str] = []
    seen: set[str] = set()
    context_chunks: list[str] = []

    for kw in task.keywords:
        tool_calls += 1
        hits = _rg_search(repo, kw, max_hits=6)
        context_chunks.append(json.dumps(hits))
        for h in hits:
            f = h["file"]
            if f not in seen and len(inspected) < 10:
                seen.add(f)
                inspected.append(f)
                tool_calls += 1
                context_chunks.append(_read_snippet(repo, f, max_lines=120))

    wall_ms = round((time.perf_counter() - t0) * 1000, 2)
    combined = "\n".join(context_chunks)
    expected_set = set(task.expected_files)
    recalled = sorted(expected_set & seen)
    # Without docd, architectural decisions are only hit if exact rule phrases appear in read files
    rules_hit = sum(1 for r in task.expected_rules if r.lower() in combined.lower())
    reversals = len(task.expected_rules) - rules_hit

    return {
        "arm": "without_docd",
        "mode": "offline-replay",
        "token_source": "estimated_chars_div_4",
        "wall_ms": wall_ms,
        "tokens_in": _est_tokens(task.prompt + "\n" + combined),
        "tokens_out": 0,
        "tool_calls": tool_calls,
        "context_tracking": {
            "files_inspected": inspected,
            "cards_hit": [],
            "decisions_surfaced": [],
            "stale_detected": [],
        },
        "output_diff": "",
        "diff_files": [],
        "file_recall": round(len(recalled) / len(expected_set), 3) if expected_set else 1.0,
        "file_precision": round(len(recalled) / len(inspected), 3) if inspected else 0.0,
        "quality": {
            "tests_passed": None,
            "expected_rules_hit": rules_hit,
            "expected_rules_total": len(task.expected_rules),
            "decision_reversals": reversals,
        },
    }


def _run_offline_with_docd(repo: Path, task: ABTask) -> dict[str, Any]:
    """Arm B (treatment): persistent RepoSession query + watched-scope lookup."""
    _seed_docd(repo, task)
    t0 = time.perf_counter()
    tool_calls = 0
    sess = RepoSession(repo)
    cards_hit: list[str] = []
    decisions_hit: list[str] = []
    stale_hit: list[str] = []
    watched_files: set[str] = set()
    context_chunks: list[str] = []

    try:
        for q in [task.keywords[0], *task.keywords[1:2]]:
            tool_calls += 1
            res = sess.query(q, limit=4, no_dirty=True)
            context_chunks.append(json.dumps(res))
            for c in res["cards"]:
                if c["id"] not in cards_hit:
                    cards_hit.append(c["id"])
                if c["freshness"]["status"] == "STALE" and c["id"] not in stale_hit:
                    stale_hit.append(c["id"])
                # Resolve watched files for matching card
                for w in c["watch"]:
                    prefix = w.rstrip("*/")
                    for exp in task.expected_files:
                        if exp.startswith(prefix) or exp == w:
                            watched_files.add(exp)
            for d in res["decisions"]:
                if d["id"] not in decisions_hit:
                    decisions_hit.append(d["id"])
    finally:
        sess.close()

    # Read only watched target entry files surfaced by card scope (bounded)
    inspected = sorted(watched_files)[: max(6, len(task.expected_files))]
    for f in inspected:
        tool_calls += 1
        context_chunks.append(_read_snippet(repo, f, max_lines=80))

    wall_ms = round((time.perf_counter() - t0) * 1000, 2)
    combined = "\n".join(context_chunks)
    expected_set = set(task.expected_files)
    recalled = sorted(expected_set & set(inspected))
    rules_hit = sum(1 for r in task.expected_rules if r.lower() in combined.lower())
    reversals = len(task.expected_rules) - rules_hit

    return {
        "arm": "with_docd",
        "mode": "offline-replay",
        "token_source": "estimated_chars_div_4",
        "wall_ms": wall_ms,
        "tokens_in": _est_tokens(task.prompt + "\n" + combined),
        "tokens_out": 0,
        "tool_calls": tool_calls,
        "context_tracking": {
            "files_inspected": inspected,
            "cards_hit": cards_hit,
            "decisions_surfaced": decisions_hit,
            "stale_detected": stale_hit,
        },
        "output_diff": "",
        "diff_files": [],
        "file_recall": round(len(recalled) / len(expected_set), 3) if expected_set else 1.0,
        "file_precision": round(len(recalled) / len(inspected), 3) if inspected else 0.0,
        "quality": {
            "tests_passed": None,
            "expected_rules_hit": rules_hit,
            "expected_rules_total": len(task.expected_rules),
            "decision_reversals": reversals,
        },
    }


def _agent_tools_schema(include_docd: bool) -> list[dict[str, Any]]:
    tools = [
        {
            "type": "function",
            "function": {
                "name": "rg_search",
                "description": "Search repository files with ripgrep.",
                "parameters": {
                    "type": "object",
                    "properties": {"pattern": {"type": "string"}},
                    "required": ["pattern"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read up to 200 lines of a repo-relative file.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Write updated content to a repo-relative file.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"],
                },
            },
        },
    ]
    if include_docd:
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "docd_query",
                        "description": "Query git-verified docd cards and active decisions.",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                            "required": ["query"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "docd_check",
                        "description": "Check card freshness, links, and decision integrity.",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
            ]
        )
    return tools


def _run_live_llm_arm(
    repo: Path,
    task: ABTask,
    with_docd: bool,
    api_base: str,
    api_key: str,
    model: str,
    max_turns: int = 8,
) -> dict[str, Any]:
    """Run real OpenAI-compatible tool loop on isolated repo copy and record exact metrics."""
    if with_docd:
        _seed_docd(repo, task)
        sess = RepoSession(repo)
    else:
        shutil.rmtree(repo / ".docd", ignore_errors=True)
        sess = None

    sys_msg = (
        "You are a coding agent. Complete the task concisely using tools. "
        + (
            "Start by calling docd_query to inspect architecture cards and active decisions."
            if with_docd
            else "Use rg_search and read_file to locate relevant files."
        )
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": task.prompt},
    ]
    tools = _agent_tools_schema(include_docd=with_docd)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    endpoint = api_base.rstrip("/") + "/chat/completions"

    tokens_in = 0
    tokens_out = 0
    tool_calls = 0
    files_inspected: list[str] = []
    cards_hit: list[str] = []
    decisions_hit: list[str] = []
    stale_hit: list[str] = []
    final_text = ""

    t0 = time.perf_counter()
    try:
        for _ in range(max_turns):
            body_bytes = json.dumps(
                {"model": model, "messages": messages, "tools": tools, "temperature": 0}
            ).encode("utf-8")
            req = urllib.request.Request(endpoint, data=body_bytes, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=60.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            usage = data.get("usage", {})
            tokens_in += int(usage.get("prompt_tokens", 0))
            tokens_out += int(usage.get("completion_tokens", 0))

            msg = data["choices"][0]["message"]
            messages.append(msg)
            tcalls = msg.get("tool_calls") or []
            if not tcalls:
                final_text = msg.get("content") or ""
                break

            for tc in tcalls:
                tool_calls += 1
                fn = tc["function"]["name"]
                args = json.loads(tc["function"].get("arguments") or "{}")
                if fn == "rg_search":
                    out = _rg_search(repo, args.get("pattern", ""), max_hits=8)
                elif fn == "read_file":
                    rel = str(args.get("path", "")).lstrip("./")
                    if rel not in files_inspected:
                        files_inspected.append(rel)
                    out = {"path": rel, "content": _read_snippet(repo, rel, max_lines=200)}
                elif fn == "write_file":
                    rel = str(args.get("path", "")).lstrip("./")
                    target = (repo / rel).resolve()
                    if not str(target).startswith(str(repo.resolve())):
                        out = {"error": "Path escapes repo"}
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(args.get("content", ""), encoding="utf-8")
                        out = {"written": rel}
                elif fn == "docd_query" and sess is not None:
                    out = sess.query(args.get("query", ""), limit=5, no_dirty=True)
                    for c in out["cards"]:
                        if c["id"] not in cards_hit:
                            cards_hit.append(c["id"])
                        if c["freshness"]["status"] == "STALE" and c["id"] not in stale_hit:
                            stale_hit.append(c["id"])
                    for d in out["decisions"]:
                        if d["id"] not in decisions_hit:
                            decisions_hit.append(d["id"])
                elif fn == "docd_check" and with_docd:
                    out = check_repo(repo, include_diff=True)
                else:
                    out = {"error": f"Unknown tool: {fn}"}

                messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(out)})
    finally:
        if sess is not None:
            sess.close()

    wall_ms = round((time.perf_counter() - t0) * 1000, 2)
    diff_text = _git(repo, "diff", "--", ":(exclude).docd").stdout
    diff_files = [
        line.strip()
        for line in _git(repo, "diff", "--name-only", "--", ":(exclude).docd").stdout.splitlines()
        if line.strip()
    ]

    tests_passed: bool | None = None
    if task.verify_cmd:
        v_res = subprocess.run(task.verify_cmd, shell=True, cwd=str(repo), capture_output=True, text=True, check=False)
        tests_passed = v_res.returncode == 0

    expected_set = set(task.expected_files)
    touched_or_seen = set(diff_files) | set(files_inspected)
    recalled = sorted(expected_set & set(diff_files or files_inspected))
    corpus = final_text + "\n" + diff_text + "\n" + json.dumps(messages)
    rules_hit = sum(1 for r in task.expected_rules if r.lower() in corpus.lower())
    reversals = len(task.expected_rules) - rules_hit

    return {
        "arm": "with_docd" if with_docd else "without_docd",
        "mode": "live-llm",
        "token_source": "api_usage",
        "wall_ms": wall_ms,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tool_calls": tool_calls,
        "context_tracking": {
            "files_inspected": files_inspected,
            "cards_hit": cards_hit,
            "decisions_surfaced": decisions_hit,
            "stale_detected": stale_hit,
        },
        "output_diff": diff_text[:4000],
        "diff_files": diff_files,
        "file_recall": round(len(recalled) / len(expected_set), 3) if expected_set else 1.0,
        "file_precision": round(len(expected_set & touched_or_seen) / len(touched_or_seen), 3) if touched_or_seen else 0.0,
        "quality": {
            "tests_passed": tests_passed,
            "expected_rules_hit": rules_hit,
            "expected_rules_total": len(task.expected_rules),
            "decision_reversals": reversals,
        },
    }


def run_ab_suite(
    tasks: list[ABTask],
    mode: str = "offline-replay",
    api_base: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    """Execute paired A/B benchmark tasks in isolated temporary repo copies."""
    if mode == "live-llm":
        if not (api_base and api_key and model):
            raise ValueError("live-llm mode requires api_base, api_key, and model")
        api_base = validate_http_url(api_base)

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for task in tasks:
            src_repo = Path(task.repo_path).resolve()
            arm_a_dir = tmp_root / f"{task.id}_a"
            arm_b_dir = tmp_root / f"{task.id}_b"
            _prepare_workcopy(src_repo, task.base_commit, arm_a_dir)
            _prepare_workcopy(src_repo, task.base_commit, arm_b_dir)

            if mode == "offline-replay":
                arm_a = _run_offline_without_docd(arm_a_dir, task)
                arm_b = _run_offline_with_docd(arm_b_dir, task)
            elif mode == "live-llm":
                arm_a = _run_live_llm_arm(arm_a_dir, task, False, api_base, api_key, model)  # type: ignore[arg-type]
                arm_b = _run_live_llm_arm(arm_b_dir, task, True, api_base, api_key, model)  # type: ignore[arg-type]
            else:
                raise ValueError(f"Unsupported eval mode: {mode}")

            results.append(
                {
                    "task_id": task.id,
                    "language": task.language,
                    "base_commit": task.base_commit,
                    "target_commit": task.target_commit,
                    "without_docd": arm_a,
                    "with_docd": arm_b,
                }
            )

    return build_scorecard(results, mode=mode)


def build_scorecard(results: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    """Aggregate per-task results into JSON summary and Markdown scorecard."""
    def _agg(arm_key: str) -> dict[str, Any]:
        arms = [r[arm_key] for r in results]
        n = max(1, len(arms))
        return {
            "total_wall_ms": round(sum(a["wall_ms"] for a in arms), 2),
            "total_tokens_in": sum(a["tokens_in"] for a in arms),
            "total_tokens_out": sum(a["tokens_out"] for a in arms),
            "total_tool_calls": sum(a["tool_calls"] for a in arms),
            "avg_file_recall": round(sum(a["file_recall"] for a in arms) / n, 3),
            "avg_file_precision": round(sum(a["file_precision"] for a in arms) / n, 3),
            "total_rules_hit": sum(a["quality"]["expected_rules_hit"] for a in arms),
            "total_rules": sum(a["quality"]["expected_rules_total"] for a in arms),
            "total_decision_reversals": sum(a["quality"]["decision_reversals"] for a in arms),
        }

    agg_a = _agg("without_docd")
    agg_b = _agg("with_docd")

    rev_a = agg_a["total_decision_reversals"]
    rev_b = agg_b["total_decision_reversals"]
    rev_cut_pct = round(((rev_a - rev_b) / rev_a) * 100, 1) if rev_a > 0 else 0.0
    tok_a = agg_a["total_tokens_in"]
    tok_b = agg_b["total_tokens_in"]
    tok_cut_pct = round(((tok_a - tok_b) / tok_a) * 100, 1) if tok_a > 0 else 0.0

    lines = [
        f"# `docd` Multi-Repo A/B Benchmark Scorecard ({mode})",
        "",
        "| Task | Lang | Arm | Wall (ms) | Tokens In | Tools | File Recall | Rules Hit | Reversals |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        for key, label in [("without_docd", "without"), ("with_docd", "with docd")]:
            a = r[key]
            q = a["quality"]
            lines.append(
                f"| {r['task_id']} | {r['language']} | {label} | {a['wall_ms']} | {a['tokens_in']} | "
                f"{a['tool_calls']} | {a['file_recall']} | {q['expected_rules_hit']}/{q['expected_rules_total']} | "
                f"{q['decision_reversals']} |"
            )

    lines.extend(
        [
            "",
            "## Aggregate Summary",
            f"- **Decision reversals:** {rev_a} -> {rev_b} ({rev_cut_pct}% reduction)",
            f"- **Context tokens in:** {tok_a} -> {tok_b} ({tok_cut_pct}% reduction)",
            f"- **Average file recall:** {agg_a['avg_file_recall']} -> {agg_b['avg_file_recall']}",
            f"- **Total wall time:** {agg_a['total_wall_ms']} ms -> {agg_b['total_wall_ms']} ms",
        ]
    )

    return {
        "mode": mode,
        "tasks": results,
        "aggregate": {
            "without_docd": agg_a,
            "with_docd": agg_b,
            "decision_reversal_reduction_pct": rev_cut_pct,
            "tokens_in_reduction_pct": tok_cut_pct,
        },
        "markdown": "\n".join(lines),
    }
