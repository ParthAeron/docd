"""Run extended multi-repo scale + Day-0 bootstrap + A/B evaluation benchmarks in Docker."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from docd.ab_eval import load_tasks, run_ab_suite
from docd.bootstrap import run_bootstrap
from docd.coverage import compute_coverage
from docd.git_ops import tracked_file_count

REPOS = [
    ("honojs/hono", "/bench/hono", "TypeScript"),
    ("vitejs/vite", "/bench/vite", "TypeScript"),
    ("encode/httpx", "/bench/httpx", "Python"),
    ("fastapi/fastapi", "/bench/fastapi", "Python"),
    ("spf13/cobra", "/bench/cobra", "Go"),
    ("gin-gonic/gin", "/bench/gin", "Go"),
    ("BurntSushi/ripgrep", "/bench/ripgrep", "Rust"),
    ("synthetic-100k", "/bench/scale100k", "Python (Scale)"),
]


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
        boot = run_bootstrap(repo, commit_window=200, depth=2, top_n=8, parse_budget=1500, update_map=True)
        boot_ms = round((time.perf_counter() - t0) * 1000, 2)

        t1 = time.perf_counter()
        cov = compute_coverage(repo, commit_window=200, depth=2, top_n=5)
        cov_ms = round((time.perf_counter() - t1) * 1000, 2)

        top_cands = [c["directory"] for c in boot["candidates"][:3]]
        repo_rows.append(
            {
                "repo": name,
                "language": lang,
                "tracked_files": files,
                "ast_parsed": boot["ast_parsed_files"],
                "bootstrap_ms": boot_ms,
                "coverage_ms": cov_ms,
                "top_3_hotspots": top_cands,
            }
        )
        # Clean .docd after measuring so source clones stay pristine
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
