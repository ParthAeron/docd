"""Benchmark Day-0 bootstrap, coverage, check, and MCP query across small to 100k-file repos + 12-task A/B eval."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import yaml

from docd.ab_eval import load_tasks, run_ab_suite
from docd.bootstrap import run_bootstrap
from docd.coverage import compute_coverage
from docd.git_ops import tracked_file_count
from docd.index import RepoSession, check_repo, stamp_cards
from docd.store import init_store

REPOS = [
    ("spf13/cobra", "/bench/cobra", "Go"),
    ("encode/httpx", "/bench/httpx", "Python"),
    ("gin-gonic/gin", "/bench/gin", "Go"),
    ("BurntSushi/ripgrep", "/bench/ripgrep", "Rust"),
    ("honojs/hono", "/bench/hono", "TypeScript"),
    ("vitejs/vite", "/bench/vite", "TypeScript"),
    ("fastapi/fastapi", "/bench/fastapi", "Python"),
    ("django/django", "/bench/django", "Python"),
    ("kubernetes/kubernetes", "/bench/kubernetes", "Go"),
    ("vercel/next.js", "/bench/nextjs", "TypeScript + Rust"),
    ("microsoft/TypeScript", "/bench/typescript", "Go (tsc)"),
    ("synthetic-100k", "/bench/scale100k", "Python (Scale)"),
]


def _seed_cards_from_bootstrap(repo: Path, boot: dict) -> list[str]:
    init_store(repo)
    created: list[str] = []
    for cand in boot["candidates"][:10]:
        sc = cand["suggested_card"]
        cid = sc["id"]
        p = repo / ".docd" / "cards" / f"{cid}.md"
        meta = {
            "id": cid,
            "title": f"{cand['directory']} Subsystem",
            "kind": sc["kind"],
            "watch": sc["watch"],
            "verified_commit": None,
            "links": [],
            "tags": [],
        }
        fm = yaml.safe_dump(meta, sort_keys=False).strip()
        p.write_text(f"---\n{fm}\n---\n\nCentral: {cand['central_files'][:2]}\n", encoding="utf-8")
        created.append(cid)
    if created:
        stamp_cards(repo, all_cards=True)
    return created


def main() -> None:
    out_dir = Path("/app/benchmarks/results")
    out_dir.mkdir(parents=True, exist_ok=True)

    repo_rows = []
    for name, rpath_str, lang in REPOS:
        repo = Path(rpath_str)
        if not repo.exists():
            continue
        subprocess.run(["rm", "-rf", str(repo / ".docd")], check=True)
        files = tracked_file_count(repo)

        t0 = time.perf_counter()
        boot = run_bootstrap(repo, commit_window=200, depth=2, top_n=10, parse_budget=1500, update_map=True)
        boot_ms = round((time.perf_counter() - t0) * 1000, 2)

        t1 = time.perf_counter()
        compute_coverage(repo, commit_window=200, depth=2, top_n=5)
        cov_ms = round((time.perf_counter() - t1) * 1000, 2)

        # Seed up to 10 cards from bootstrap and measure check + warm RepoSession query latency
        created = _seed_cards_from_bootstrap(repo, boot)
        t2 = time.perf_counter()
        check_repo(repo)
        check_ms = round((time.perf_counter() - t2) * 1000, 2)

        sess = RepoSession(repo)
        warm_ms = 0.0
        try:
            if created:
                sess.query(created[0], limit=3, no_dirty=True)
                t3 = time.perf_counter()
                sess.query(created[0], limit=3, no_dirty=True)
                warm_ms = round((time.perf_counter() - t3) * 1000, 2)
        finally:
            sess.close()

        repo_rows.append(
            {
                "repo": name,
                "language": lang,
                "tracked_files": files,
                "ast_parsed": boot["ast_parsed_files"],
                "bootstrap_ms": boot_ms,
                "coverage_ms": cov_ms,
                "check_ms": check_ms,
                "warm_query_ms": warm_ms,
                "top_3_hotspots": [c["directory"] for c in boot["candidates"][:3]],
            }
        )
        subprocess.run(["rm", "-rf", str(repo / ".docd")], check=True)

    tasks = load_tasks(Path("/app/benchmarks/ab_tasks.json"))
    ab_report = run_ab_suite(tasks, mode="offline-replay")

    (out_dir / "repo_bootstrap_results.json").write_text(json.dumps(repo_rows, indent=2), encoding="utf-8")
    (out_dir / "ab_results.json").write_text(json.dumps(ab_report, indent=2), encoding="utf-8")
    (out_dir / "ab_scorecard.md").write_text(ab_report["markdown"] + "\n", encoding="utf-8")

    print(json.dumps({"repos": repo_rows, "ab_aggregate": ab_report["aggregate"]}, indent=2))
    print("\n" + ab_report["markdown"])


if __name__ == "__main__":
    main()
