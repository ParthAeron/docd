"""One-shot Docker verification suite:
1) Real historical commit replay on honojs/hono (linear v5.0.0 -> HEAD chain)
2) >100,000-file git repository latency & drift-precision benchmark
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from docd.cli import main as cli_main
from docd.index import query_context
from docd.store import append_decision, init_store


def _run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, check=True)


def _docd_json(args: list[str], repo: Path) -> tuple[int, dict]:
    res = subprocess.run(["docd", *args, "--repo", str(repo), "--json"], capture_output=True, text=True, check=False)
    return res.returncode, json.loads(res.stdout)


def _write_card(
    repo: Path,
    cid: str,
    title: str,
    kind: str,
    watch: list[str],
    links: list[str],
    tags: list[str],
    body: str,
) -> None:
    p = repo / ".docd" / "cards" / f"{cid}.md"
    watch_yaml = "\n".join(f"  - {w}" for w in watch)
    links_block = "links:\n" + "\n".join(f"  - {l}" for l in links) if links else "links: []"
    tags_block = "tags:\n" + "\n".join(f"  - {t}" for t in tags) if tags else "tags: []"
    p.write_text(
        f"---\nid: {cid}\ntitle: {title}\nkind: {kind}\nwatch:\n{watch_yaml}\n"
        f"verified_commit: null\n{links_block}\n{tags_block}\n---\n\n{body.strip()}\n",
        encoding="utf-8",
    )


def run_hono_replay(hono: Path) -> dict:
    print("=== PART A: Hono Historical Replay (v5.0.0 f2d1868 -> 292f746) ===")
    _run(["rm", "-rf", str(hono / ".docd")])
    _run(["git", "-C", str(hono), "checkout", "-q", "-f", "f2d1868"])
    _run(["git", "-C", str(hono), "clean", "-fdq"])

    init_store(hono)
    d1 = append_decision(
        hono,
        ["src/hono-base.ts", "src/compose.ts", "src/helper/handler/**"],
        "Dispatch uses koa-style onion middleware via compose(); COMPOSED_HANDLER marks pre-wrapped handlers.",
        "Avoids double-wrapping middleware and preserves async next() ordering guarantees.",
        created="2026-09-01",
    )
    d2 = append_decision(
        hono,
        ["src/router.ts", "src/router/**"],
        "All router implementations must enforce identical param safety rejections and throw UnsupportedPathError for unsupported routes.",
        "SmartRouter switches between RegExpRouter/TrieRouter/LinearRouter; divergent validation causes silent security/routing mismatches.",
        created="2026-09-01",
    )
    d3 = append_decision(
        hono,
        ["src/middleware/**", "build/**"],
        "Middleware type augmentations (ContextVariableMap) must resolve under NodeNext declaration emit.",
        "Preserves downstream TS type inference for distributed ESM/NodeNext consumers.",
        created="2026-09-01",
    )

    _write_card(
        hono,
        "request-dispatch",
        "Request Dispatch & Handler Composition",
        "flow",
        ["src/hono-base.ts", "src/compose.ts", "src/context.ts", "src/helper/handler/**"],
        ["router-contract", d1.id],
        ["dispatch", "compose", "middleware", "composeHandlers"],
        "Incoming Fetch requests match routes via Router<T>, build Context, and execute onion middleware via compose().\n"
        "Verify: `bun test src/hono.test.ts src/compose.test.ts`.",
    )
    _write_card(
        hono,
        "router-contract",
        "Poly-Router Invariants & Param Safety",
        "invariant",
        ["src/router.ts", "src/router/**"],
        [d2.id],
        ["router", "regex", "linear-router", "pattern-router", "reg-exp-router", "trie-router"],
        "All routers implement Router<T> (add/match) and must reject unsafe or unsupported route syntax uniformly.\n"
        "Verify: `bun test src/router/common.case.test.ts`.",
    )
    _write_card(
        hono,
        "rpc-client",
        "Typed RPC Client (hc)",
        "flow",
        ["src/client/**"],
        [],
        ["client", "hc", "rpc", "url", "replaceUrlParam"],
        "Typed client infers route schemas from Hono app types and builds requests via utils.ts.\n"
        "Verify: `bun test src/client/client.test.ts`.",
    )
    _write_card(
        hono,
        "jsx-runtime",
        "JSX Server/DOM Rendering",
        "flow",
        ["src/jsx/**"],
        [],
        ["jsx", "dom", "render", "signal"],
        "Hono JSX supports SSR streaming, signals, and lightweight DOM rendering.\n"
        "Verify: `bun test src/jsx/index.test.tsx`.",
    )
    _write_card(
        hono,
        "middleware-and-dts",
        "Middleware & NodeNext Declaration Emit",
        "boundary",
        ["src/middleware/**", "build/**", "vite.config.ts"],
        [d3.id],
        ["middleware", "dts", "nodenext", "jwk", "method-override"],
        "Middleware packages augment ContextVariableMap and rely on build/dts-plugins.ts for NodeNext emit.\n"
        "Verify: `bun test build/declaration-emit.test.ts`.",
    )

    assert cli_main(["stamp", "--all", "--repo", str(hono)]) == 0
    rc, chk0 = _docd_json(["check"], hono)
    assert rc == 0 and chk0["stale_or_unverified"] == 0

    replay_log = []

    # Step 1: ef4f663 (linear-router optional regex param)
    _run(["git", "-C", str(hono), "checkout", "-q", "ef4f663"])
    rc, chk1 = _docd_json(["check", "--diff"], hono)
    stale1 = sorted(c["id"] for c in chk1["cards"] if c["status"] == "STALE")
    assert stale1 == ["router-contract"], f"Expected ['router-contract'], got {stale1}"
    rc_path = hono / ".docd" / "cards" / "router-contract.md"
    rc_path.write_text(
        rc_path.read_text(encoding="utf-8") + "- LinearRouter allows optional regex params in middle segments (#5732).\n",
        encoding="utf-8",
    )
    assert cli_main(["stamp", "router-contract", "--repo", str(hono)]) == 0
    replay_log.append({"step": "ef4f663", "stale": stale1, "check_ms": chk1["elapsed_ms"]})

    # Step 2: 1821a1c (jsx/dom ref cleanup)
    _run(["git", "-C", str(hono), "checkout", "-q", "1821a1c"])
    rc, chk2 = _docd_json(["check", "--diff"], hono)
    stale2 = sorted(c["id"] for c in chk2["cards"] if c["status"] == "STALE")
    assert stale2 == ["jsx-runtime"], f"Expected ['jsx-runtime'], got {stale2}"
    jsx_path = hono / ".docd" / "cards" / "jsx-runtime.md"
    jsx_path.write_text(
        jsx_path.read_text(encoding="utf-8") + "- DOM ref callbacks treat only returned functions as cleanup handlers (#5709).\n",
        encoding="utf-8",
    )
    assert cli_main(["stamp", "jsx-runtime", "--repo", str(hono)]) == 0
    replay_log.append({"step": "1821a1c", "stale": stale2, "check_ms": chk2["elapsed_ms"]})

    # Step 3: 26084db (NodeNext middleware dts emit) - jumps past 79bd277 too
    _run(["git", "-C", str(hono), "checkout", "-q", "26084db"])
    rc, chk3 = _docd_json(["check", "--diff"], hono)
    stale3 = sorted(c["id"] for c in chk3["cards"] if c["status"] == "STALE")
    assert stale3 == ["middleware-and-dts", "router-contract"], f"Got {stale3}"
    # Supersede D-003 -> D-004 cleanly via append-only cli
    d4 = append_decision(
        hono,
        ["src/middleware/**", "build/**", "vite.config.ts"],
        "Middleware ContextVariableMap augmentations must pass build/declaration-emit.test.ts under NodeNext via build/dts-plugins.ts.",
        "Commit 26084db fixed NodeNext module augmentation resolution in dts-plugins and vite.config.ts.",
        supersedes=d3.id,
        created="2026-09-02",
    )
    _write_card(
        hono,
        "middleware-and-dts",
        "Middleware & NodeNext Declaration Emit",
        "boundary",
        ["src/middleware/**", "build/**", "vite.config.ts"],
        [d4.id],
        ["middleware", "dts", "nodenext", "jwk", "method-override"],
        "Middleware packages augment ContextVariableMap; build/dts-plugins.ts rewrites emit paths for NodeNext.\n"
        "Verify: `bun test build/declaration-emit.test.ts`.",
    )
    assert cli_main(["stamp", "middleware-and-dts", "router-contract", "--repo", str(hono)]) == 0
    replay_log.append({"step": "26084db", "stale": stale3, "check_ms": chk3["elapsed_ms"]})

    # Step 4: 528c479 (6-commit pile-up: linear-router/pattern-router/reg-exp-router + client replaceUrlParam)
    _run(["git", "-C", str(hono), "checkout", "-q", "528c479"])
    rc, chk4 = _docd_json(["check", "--diff"], hono)
    stale4 = sorted(c["id"] for c in chk4["cards"] if c["status"] == "STALE")
    assert stale4 == ["router-contract", "rpc-client"], f"Got {stale4}"
    rc_path.write_text(
        rc_path.read_text(encoding="utf-8")
        + "- Reject leading `^` in regex params across RegExpRouter/PatternRouter and pass path to UnsupportedPathError (#5737, #5738).\n",
        encoding="utf-8",
    )
    assert cli_main(["stamp", "router-contract", "rpc-client", "--repo", str(hono)]) == 0
    replay_log.append({"step": "528c479 (6-commit pile-up)", "stale": stale4, "check_ms": chk4["elapsed_ms"]})

    # Step 5: 292f746 (HEAD: method-override case, regex backrefs/named groups, __proto__ across all routers, jwk augmentation)
    _run(["git", "-C", str(hono), "checkout", "-q", "292f746"])
    rc, chk5 = _docd_json(["check", "--diff"], hono)
    stale5 = sorted(c["id"] for c in chk5["cards"] if c["status"] == "STALE")
    assert stale5 == ["middleware-and-dts", "router-contract"], f"Got {stale5}"
    rc_path.write_text(
        rc_path.read_text(encoding="utf-8")
        + "- Reject backreferences, named groups, and `__proto__` param names across all routers (#5745, #5746).\n",
        encoding="utf-8",
    )
    assert cli_main(["stamp", "middleware-and-dts", "router-contract", "--repo", str(hono)]) == 0
    replay_log.append({"step": "292f746 (HEAD)", "stale": stale5, "check_ms": chk5["elapsed_ms"]})

    # Final full check must be completely clean and zero stale
    rc_clean, chk_clean = _docd_json(["check"], hono)
    assert rc_clean == 0 and chk_clean["stale_or_unverified"] == 0 and not chk_clean["errors"]

    # Step 6: Context Query Precision & Speed
    t0 = time.perf_counter()
    q_path = query_context(hono, "src/router/linear-router/router.ts")
    q_path_ms = round((time.perf_counter() - t0) * 1000, 2)
    assert q_path["cards"][0]["id"] == "router-contract"
    assert q_path["cards"][0]["freshness"]["status"] == "FRESH"
    assert any(d["id"] == "D-002" for d in q_path["decisions"])

    t0 = time.perf_counter()
    q_text = query_context(hono, "NodeNext ContextVariableMap middleware")
    q_text_ms = round((time.perf_counter() - t0) * 1000, 2)
    assert q_text["cards"][0]["id"] == "middleware-and-dts"
    assert any(d["id"] == "D-004" for d in q_text["decisions"])
    assert not any(d["id"] == "D-003" for d in q_text["decisions"]), "Superseded D-003 must not surface as active"

    # Step 7: Mechanical catch of broken links
    rc_orig = rc_path.read_text(encoding="utf-8")
    rc_path.write_text(rc_orig + "\nSee [broken](./does-not-exist.md).\n", encoding="utf-8")
    rc_bad, chk_bad = _docd_json(["check"], hono)
    assert rc_bad == 1 and len(chk_bad["errors"]) == 1
    rc_path.write_text(rc_orig, encoding="utf-8")

    # Step 8: Day-0 bootstrap check on clean hono checkout
    _run(["rm", "-rf", str(hono / ".docd")])
    _, boot_hono = _docd_json(["bootstrap", "--top", "10"], hono)

    return {
        "replay_steps": replay_log,
        "query_path_ms": q_path_ms,
        "query_text_ms": q_text_ms,
        "broken_link_caught": True,
        "superseded_d003_hidden": True,
        "bootstrap_hono_ms": boot_hono["elapsed_ms"],
        "bootstrap_hono_ast_files": boot_hono["ast_parsed_files"],
        "bootstrap_hono_top3": [c["directory"] for c in boot_hono["candidates"][:3]],
    }


def run_100k_scale_benchmark(scale_repo: Path) -> dict:
    print("=== PART B: >100k-File Scale Benchmark ===")
    _run(["rm", "-rf", str(scale_repo)])
    scale_repo.mkdir(parents=True, exist_ok=True)
    _run(["git", "init"], cwd=scale_repo)
    _run(["git", "config", "user.email", "bench@example.com"], cwd=scale_repo)
    _run(["git", "config", "user.name", "Bench"], cwd=scale_repo)

    t_gen = time.perf_counter()
    for svc in range(100):
        sdir = scale_repo / "services" / f"svc-{svc:03d}"
        sdir.mkdir(parents=True, exist_ok=True)
        for mod in range(1001):
            (sdir / f"mod_{mod:04d}.py").write_text(f"SVC = {svc}\nMOD = {mod}\n", encoding="utf-8")
    _run(["git", "add", "."], cwd=scale_repo)
    _run(["git", "commit", "-q", "-m", "seed 100k files"], cwd=scale_repo)
    gen_s = round(time.perf_counter() - t_gen, 2)

    init_store(scale_repo)
    for svc in range(100):
        _write_card(
            scale_repo,
            f"svc-{svc:03d}",
            f"Service {svc:03d} Flow",
            "flow",
            [f"services/svc-{svc:03d}/**"],
            [],
            [f"svc-{svc:03d}", "retry" if svc == 83 else "worker"],
            f"Handles domain {svc:03d} requests and retry backoff queues.\n",
        )
    for svc in range(50):
        append_decision(
            scale_repo,
            [f"services/svc-{svc:03d}/**"],
            f"Service {svc:03d} must enforce idempotency keys.",
            "Prevent duplicate side effects on retries.",
        )
    assert cli_main(["stamp", "--all", "--repo", str(scale_repo)]) == 0

    (scale_repo / "services" / "svc-017" / "mod_0042.py").write_text("SVC = 17\nMOD = 42\nUPDATED = True\n", encoding="utf-8")
    (scale_repo / "services" / "svc-083" / "mod_0999.py").write_text("SVC = 83\nMOD = 999\nRETRY = 3\n", encoding="utf-8")
    _run(["git", "add", "services/"], cwd=scale_repo)
    _run(["git", "commit", "-q", "-m", "update 2 services"], cwd=scale_repo)

    _, stats = _docd_json(["stats"], scale_repo)
    _, chk = _docd_json(["check"], scale_repo)
    stale_ids = sorted(c["id"] for c in chk["cards"] if c["status"] == "STALE")
    assert stale_ids == ["svc-017", "svc-083"], f"Got {stale_ids}"

    _, q_cold = _docd_json(["query", "services/svc-017/mod_0042.py"], scale_repo)
    _, q_warm = _docd_json(["query", "retry backoff svc-083"], scale_repo)
    _, cov = _docd_json(["coverage"], scale_repo)

    # Benchmark persistent MCP stdio warm queries on 100,100 tracked files
    async def _bench_mcp() -> dict:
        params = StdioServerParameters(command="docd", args=["mcp", "--repo", str(scale_repo)])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                # Warmup
                await session.call_tool("docd_query", {"query": "services/svc-017/mod_0042.py"})
                scoped_ms: list[float] = []
                nodirty_ms: list[float] = []
                for q in [
                    "services/svc-017/mod_0042.py",
                    "retry backoff svc-083",
                    "services/svc-042/mod_0010.py",
                    "domain 050",
                    "services/svc-099/mod_0001.py",
                ]:
                    t0 = time.perf_counter()
                    await session.call_tool("docd_query", {"query": q, "no_dirty": False})
                    scoped_ms.append(round((time.perf_counter() - t0) * 1000, 2))

                    t1 = time.perf_counter()
                    await session.call_tool("docd_query", {"query": q, "no_dirty": True})
                    nodirty_ms.append(round((time.perf_counter() - t1) * 1000, 2))
                return {
                    "mcp_warm_scoped_ms": scoped_ms,
                    "mcp_warm_scoped_p95_ms": max(scoped_ms),
                    "mcp_warm_no_dirty_ms": nodirty_ms,
                    "mcp_warm_no_dirty_p95_ms": max(nodirty_ms),
                }

    mcp_stats = asyncio.run(_bench_mcp())

    # Clear .docd to measure true cold Day-0 bootstrap on 100,100 tracked files
    _run(["rm", "-rf", str(scale_repo / ".docd")])
    _, boot_100k = _docd_json(["bootstrap", "--top", "10"], scale_repo)

    return {
        "fixture_gen_sec": gen_s,
        "tracked_files": stats["tracked_files"],
        "stats_ms": stats["elapsed_ms"],
        "check_100_cards_ms": chk["elapsed_ms"],
        "coverage_100k_ms": cov["elapsed_ms"],
        "coverage_pct": cov["coverage_pct"],
        "bootstrap_100k_ms": boot_100k["elapsed_ms"],
        "bootstrap_100k_ast_files": boot_100k["ast_parsed_files"],
        "bootstrap_100k_top3": [c["directory"] for c in boot_100k["candidates"][:3]],
        "stale_detected": stale_ids,
        "query_cold_ms": q_cold["elapsed_ms"],
        "query_warm_ms": q_warm["elapsed_ms"],
        **mcp_stats,
        "top_cold_card": q_cold["cards"][0]["id"],
        "top_warm_card": q_warm["cards"][0]["id"],
    }


def main() -> None:
    hono_res = run_hono_replay(Path("/bench/hono"))
    scale_res = run_100k_scale_benchmark(Path("/bench/scale100k"))
    print(json.dumps({"hono_replay": hono_res, "scale_100k": scale_res}, indent=2))


if __name__ == "__main__":
    main()
