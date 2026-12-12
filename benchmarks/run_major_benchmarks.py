"""Run A/B benchmarks specifically targeting major multi-module architectural changes."""

from __future__ import annotations

import json
from pathlib import Path

from docd.ab_eval import load_tasks, run_ab_suite


def main() -> None:
    out_dir = Path("/app/benchmarks/results")
    out_dir.mkdir(parents=True, exist_ok=True)
    tasks = load_tasks(Path("/app/benchmarks/major_change_tasks.json"))
    report = run_ab_suite(tasks, mode="offline-replay")

    (out_dir / "major_change_results.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    (out_dir / "major_change_scorecard.md").write_text(
        report["markdown"] + "\n", encoding="utf-8"
    )
    print(json.dumps(report["aggregate"], indent=2))
    print("\n" + report["markdown"])


if __name__ == "__main__":
    main()
