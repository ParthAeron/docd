"""Unit tests for docd core validation, git drift, FTS5 search, coverage, map sync, and decision immutability."""

from __future__ import annotations

import asyncio
import json
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from docd.ab_eval import ABTask, run_ab_suite
from docd.ast_graph import (
    build_reference_graph,
    extract_file_tags,
    load_or_extract_tags,
    personalized_pagerank,
)
from docd.cli import main as cli_main
from docd.coverage import compute_coverage
from docd.index import query_context
from docd.llm_runner import apply_bootstrap_llm, apply_sync_llm
from docd.store import append_decision, init_store, load_decisions


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return res.stdout.strip()


def _run_cli_json(argv: list[str]) -> tuple[int, dict]:
    buf = StringIO()
    with redirect_stdout(buf):
        rc = cli_main([*argv, "--json"])
    return rc, json.loads(buf.getvalue())


class DocdTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        _git(self.repo, "init")
        _git(self.repo, "config", "user.email", "test@example.com")
        _git(self.repo, "config", "user.name", "Test")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "auth.ts").write_text("export function verify() { return true; }\n", encoding="utf-8")
        (self.repo / "src" / "billing.ts").write_text("export function charge() { return 1; }\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "init")
        init_store(self.repo)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_drift_detection_and_stamp(self) -> None:
        card = self.repo / ".docd" / "cards" / "auth-flow.md"
        card.write_text(
            "---\n"
            "id: auth-flow\n"
            "title: Auth Verification Flow\n"
            "kind: flow\n"
            "watch:\n"
            "  - src/auth.ts\n"
            "verified_commit: null\n"
            "tags:\n"
            "  - auth\n"
            "---\n\n"
            "Token verification runs before route handlers.\n",
            encoding="utf-8",
        )
        self.assertEqual(cli_main(["stamp", "auth-flow", "--repo", str(self.repo)]), 0)
        res = query_context(self.repo, "src/auth.ts")
        self.assertEqual(res["cards"][0]["freshness"]["status"], "FRESH")

        # Edit unrelated file -> auth-flow stays FRESH
        (self.repo / "src" / "billing.ts").write_text("export function charge() { return 2; }\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "billing tweak")
        res = query_context(self.repo, "src/auth.ts")
        self.assertEqual(res["cards"][0]["freshness"]["status"], "FRESH")

        # Edit watched file -> auth-flow becomes STALE
        (self.repo / "src" / "auth.ts").write_text("export function verify() { return false; }\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "auth tweak")
        res = query_context(self.repo, "auth verification")
        self.assertEqual(res["cards"][0]["freshness"]["status"], "STALE")
        self.assertEqual(res["cards"][0]["freshness"]["changed_files"], ["src/auth.ts"])

    def test_decisions_append_only_and_tamper_detection(self) -> None:
        d1 = append_decision(self.repo, ["src/auth.ts"], "Always verify JWT exp.", "Prevent replay.")
        append_decision(self.repo, ["src/auth.ts"], "Verify JWT exp and nbf.", "Clock skew guard.", supersedes=d1.id)
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "add decisions")

        decs, errs = load_decisions(self.repo)
        self.assertEqual(errs, [])
        self.assertFalse(decs[0].active)
        self.assertTrue(decs[1].active)
        self.assertEqual(cli_main(["check", "--repo", str(self.repo)]), 0)

        # Silent tamper of D-001 must fail check
        dec_path = self.repo / ".docd" / "decisions.md"
        dec_path.write_text(dec_path.read_text(encoding="utf-8").replace("Prevent replay.", "Changed."), encoding="utf-8")
        self.assertEqual(cli_main(["check", "--repo", str(self.repo)]), 1)

    def test_broken_links_caught(self) -> None:
        card = self.repo / ".docd" / "cards" / "bad-link.md"
        card.write_text(
            "---\n"
            "id: bad-link\n"
            "title: Broken Link Card\n"
            "kind: boundary\n"
            "watch:\n"
            "  - src/auth.ts\n"
            "verified_commit: null\n"
            "links:\n"
            "  - nonexistent-card\n"
            "---\n\n"
            "See [missing](./missing.md).\n",
            encoding="utf-8",
        )
        self.assertEqual(cli_main(["check", "--repo", str(self.repo)]), 1)

    def test_diverged_branch_and_unknown_commit(self) -> None:
        base_branch = _git(self.repo, "rev-parse", "--abbrev-ref", "HEAD")
        card = self.repo / ".docd" / "cards" / "auth-flow.md"
        card.write_text(
            "---\nid: auth-flow\ntitle: Auth Flow\nkind: flow\nwatch:\n  - src/auth.ts\nverified_commit: null\n---\n\nAuth.\n",
            encoding="utf-8",
        )
        cli_main(["map", "--sync", "--repo", str(self.repo)])
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "seed card")

        # Create side branch and stamp card on side branch
        _git(self.repo, "checkout", "-b", "side-branch")
        (self.repo / "src" / "auth.ts").write_text("export const v = 2;\n", encoding="utf-8")
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-m", "side auth change")
        side_sha = _git(self.repo, "rev-parse", "HEAD")

        # Return to main branch and advance main independently so side_sha is NOT an ancestor of HEAD
        _git(self.repo, "checkout", base_branch)
        (self.repo / "src" / "billing.ts").write_text("export const b = 9;\n", encoding="utf-8")
        _git(self.repo, "add", "src/billing.ts")
        _git(self.repo, "commit", "-m", "main billing change")
        card.write_text(card.read_text(encoding="utf-8").replace("verified_commit: null", f"verified_commit: {side_sha}"), encoding="utf-8")

        rc, payload = _run_cli_json(["check", "--repo", str(self.repo)])
        self.assertEqual(rc, 0)
        self.assertEqual(payload["cards"][0]["status"], "DIVERGED_BRANCH")

        # Unknown commit SHA
        card.write_text(card.read_text(encoding="utf-8").replace(side_sha, "deadbeef" * 5), encoding="utf-8")
        rc, payload = _run_cli_json(["check", "--repo", str(self.repo)])
        self.assertEqual(rc, 0)
        self.assertEqual(payload["cards"][0]["status"], "UNKNOWN_COMMIT")

    def test_coverage_ranks_high_churn_and_ignores_noise(self) -> None:
        (self.repo / "pkg" / "hot").mkdir(parents=True)
        (self.repo / "pkg" / "cold").mkdir(parents=True)
        (self.repo / "node_modules" / "dep").mkdir(parents=True)
        (self.repo / "pkg" / "hot" / "a.ts").write_text("1", encoding="utf-8")
        (self.repo / "pkg" / "cold" / "b.ts").write_text("1", encoding="utf-8")
        (self.repo / "node_modules" / "dep" / "x.js").write_text("1", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "add packages")

        for i in range(3):
            (self.repo / "pkg" / "hot" / "a.ts").write_text(f"{i+2}", encoding="utf-8")
            _git(self.repo, "add", "pkg/hot/a.ts")
            _git(self.repo, "commit", "-m", f"hot {i}")

        card = self.repo / ".docd" / "cards" / "src-core.md"
        card.write_text(
            "---\nid: src-core\ntitle: Core\nkind: flow\nwatch:\n  - src/**\nverified_commit: null\n---\n\nCore.\n",
            encoding="utf-8",
        )
        cov = compute_coverage(self.repo, commit_window=50, depth=2, top_n=10)
        dirs = [m["directory"] for m in cov["uncovered_modules"]]
        self.assertNotIn("node_modules/dep", dirs)
        self.assertEqual(dirs[0], "pkg/hot")
        self.assertGreater(cov["uncovered_modules"][0]["recent_churn"], cov["uncovered_modules"][1]["recent_churn"])

    def test_map_sync_and_harness_idempotency(self) -> None:
        card = self.repo / ".docd" / "cards" / "auth-flow.md"
        card.write_text(
            "---\nid: auth-flow\ntitle: Auth Flow\nkind: flow\nwatch:\n  - src/auth.ts\nverified_commit: null\n---\n\nAuth.\n",
            encoding="utf-8",
        )
        _, before = _run_cli_json(["check", "--repo", str(self.repo)])
        self.assertTrue(any("not linked" in w for w in before["warnings"]))

        cli_main(["map", "--sync", "--repo", str(self.repo)])
        _, after = _run_cli_json(["check", "--repo", str(self.repo)])
        self.assertFalse(any("not linked" in w for w in after["warnings"]))

        # Harness install is idempotent
        (self.repo / "AGENTS.md").write_text("# Project Agents\n", encoding="utf-8")
        cli_main(["init", "--with-harness", "--repo", str(self.repo)])
        first_agents = (self.repo / "AGENTS.md").read_text(encoding="utf-8")
        cli_main(["init", "--with-harness", "--repo", str(self.repo)])
        second_agents = (self.repo / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(first_agents, second_agents)
        self.assertTrue((self.repo / ".agents" / "skills" / "docd" / "SKILL.md").exists())

    def test_ast_graph_polyglot_extraction_and_pagerank(self) -> None:
        (self.repo / "core").mkdir()
        (self.repo / "core" / "engine.py").write_text(
            "class EngineKernel:\n    def execute_plan(self):\n        return True\n",
            encoding="utf-8",
        )
        (self.repo / "core" / "worker.go").write_text(
            "package core\nfunc DispatchWorker() int { return 1 }\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "app.ts").write_text(
            "import { verify } from './auth'\nexport function bootApp() { return verify(); }\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "polyglot files")

        py_tags = extract_file_tags("core/engine.py", (self.repo / "core" / "engine.py").read_bytes())
        go_tags = extract_file_tags("core/worker.go", (self.repo / "core" / "worker.go").read_bytes())
        ts_tags = extract_file_tags("src/app.ts", (self.repo / "src" / "app.ts").read_bytes())
        self.assertIn("EngineKernel", py_tags.defs)
        self.assertIn("DispatchWorker", go_tags.defs)
        self.assertIn("bootApp", ts_tags.defs)
        self.assertIn("./auth", ts_tags.imports)

        files = ["src/auth.ts", "src/app.ts", "core/engine.py", "core/worker.go"]
        tags = load_or_extract_tags(self.repo, files)
        # Second load hits SQLite mtime cache
        tags_cached = load_or_extract_tags(self.repo, files)
        self.assertEqual(tags["src/app.ts"].defs, tags_cached["src/app.ts"].defs)

        adj = build_reference_graph(tags, files)
        ranks = personalized_pagerank(files, adj, {f: 1.0 for f in files})
        self.assertGreater(ranks["src/auth.ts"], ranks["src/app.ts"])

    def test_bootstrap_cochange_and_map_generation(self) -> None:
        (self.repo / "package.json").write_text('{"name":"demo"}\n', encoding="utf-8")
        (self.repo / "api").mkdir()
        (self.repo / "db").mkdir()
        (self.repo / "api" / "routes.ts").write_text("export function registerRoutes() {}\n", encoding="utf-8")
        (self.repo / "db" / "schema.ts").write_text("export function migrateSchema() {}\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "add api and db")

        for i in range(2):
            (self.repo / "api" / "routes.ts").write_text(f"export function registerRoutes() {{ return {i}; }}\n", encoding="utf-8")
            (self.repo / "db" / "schema.ts").write_text(f"export function migrateSchema() {{ return {i}; }}\n", encoding="utf-8")
            _git(self.repo, "add", "api/routes.ts", "db/schema.ts")
            _git(self.repo, "commit", "-m", f"coupled change {i}")

        rc, boot = _run_cli_json(["bootstrap", "--repo", str(self.repo)], )
        self.assertEqual(rc, 0)
        self.assertTrue(boot["map_updated"])
        self.assertIn("package.json", boot["manifests"])
        by_dir = {c["directory"]: c for c in boot["candidates"]}
        self.assertIn("api", by_dir)
        self.assertIn("db", by_dir["api"]["coupled_with"])
        map_lines = (self.repo / ".docd" / "MAP.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(map_lines), 80)

    def test_signature_drift_contract_unchanged_vs_changed(self) -> None:
        card = self.repo / ".docd" / "cards" / "auth-flow.md"
        card.write_text(
            "---\nid: auth-flow\ntitle: Auth Flow\nkind: flow\nwatch:\n  - src/auth.ts\nverified_commit: null\n---\n\nAuth.\n",
            encoding="utf-8",
        )
        cli_main(["map", "--sync", "--repo", str(self.repo)])
        self.assertEqual(cli_main(["stamp", "auth-flow", "--sig", "--repo", str(self.repo)]), 0)
        self.assertIn("sig_hash:", card.read_text(encoding="utf-8"))

        # Internal body-only edit -> STALE + contract-unchanged
        (self.repo / "src" / "auth.ts").write_text(
            "export function verify() { /* internal tweak */ return 1 === 1; }\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-m", "internal tweak")
        _, res1 = _run_cli_json(["check", "--repo", str(self.repo)])
        self.assertEqual(res1["cards"][0]["status"], "STALE")
        self.assertEqual(res1["cards"][0].get("drift_kind"), "contract-unchanged")

        # Exported signature addition -> STALE + contract-changed
        (self.repo / "src" / "auth.ts").write_text(
            "export function verify() { return true; }\nexport function revokeToken() { return false; }\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-m", "add export")
        _, res2 = _run_cli_json(["check", "--repo", str(self.repo)])
        self.assertEqual(res2["cards"][0]["status"], "STALE")
        self.assertEqual(res2["cards"][0].get("drift_kind"), "contract-changed")

    def test_mcp_stdio_roundtrip(self) -> None:
        card = self.repo / ".docd" / "cards" / "auth-flow.md"
        card.write_text(
            "---\nid: auth-flow\ntitle: Auth Flow\nkind: flow\nwatch:\n  - src/auth.ts\nverified_commit: null\n---\n\nAuth flow.\n",
            encoding="utf-8",
        )
        cli_main(["map", "--sync", "--repo", str(self.repo)])
        cli_main(["stamp", "auth-flow", "--repo", str(self.repo)])

        async def _exercise() -> None:
            params = StdioServerParameters(command="docd", args=["mcp", "--repo", str(self.repo)])
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools_res = await session.list_tools()
                    names = {t.name for t in tools_res.tools}
                    self.assertTrue({"docd_query", "docd_check", "docd_decide", "docd_stamp"}.issubset(names))

                    q_res = await session.call_tool("docd_query", {"query": "src/auth.ts"})
                    q_data = json.loads(q_res.content[0].text)
                    self.assertEqual(q_data["cards"][0]["id"], "auth-flow")
                    self.assertEqual(q_data["cards"][0]["freshness"]["status"], "FRESH")

                    d_res = await session.call_tool(
                        "docd_decide",
                        {"scope": ["src/auth.ts"], "rule": "Keep verify pure.", "why": "Testability."},
                    )
                    d_data = json.loads(d_res.content[0].text)
                    self.assertEqual(d_data["id"], "D-001")

                    chk_res = await session.call_tool("docd_check", {})
                    chk_data = json.loads(chk_res.content[0].text)
                    self.assertEqual(chk_data["errors"], [])

        asyncio.run(_exercise())

    def test_ab_eval_offline_and_live_llm_mock(self) -> None:
        (self.repo / "src" / "mirror.ts").write_text("export function mirror() { return 1; }\n", encoding="utf-8")
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-m", "add mirror")
        base_sha = _git(self.repo, "rev-parse", "HEAD")

        task = ABTask(
            id="demo-invariant",
            repo_path=str(self.repo),
            language="typescript",
            base_commit=base_sha,
            target_commit=base_sha,
            prompt="Update verify() and any coupled sibling exports.",
            keywords=["verify"],
            expected_files=["src/auth.ts", "src/mirror.ts"],
            expected_rules=["mirror.ts", "idempotency"],
            verify_cmd="python -c \"import pathlib; assert 'UPDATED' in pathlib.Path('src/mirror.ts').read_text()\"",
            seed_decisions=[
                {
                    "scope": ["src/auth.ts", "src/mirror.ts"],
                    "rule": "Changes to auth.ts verify() must update src/mirror.ts while preserving idempotency.",
                    "why": "Keep auth and mirror exports synchronized.",
                }
            ],
            seed_cards=[
                {
                    "id": "auth-mirror",
                    "title": "Auth & Mirror Coupling",
                    "kind": "invariant",
                    "watch": ["src/auth.ts", "src/mirror.ts"],
                    "links": ["D-001"],
                    "tags": ["verify", "mirror", "idempotency"],
                    "body": "verify() in src/auth.ts is coupled with src/mirror.ts; preserve idempotency.",
                }
            ],
        )

        off_res = run_ab_suite([task], mode="offline-replay")
        self.assertEqual(off_res["tasks"][0]["with_docd"]["quality"]["decision_reversals"], 0)
        self.assertGreater(off_res["tasks"][0]["without_docd"]["quality"]["decision_reversals"], 0)
        self.assertIn("Aggregate Summary", off_res["markdown"])

        # Local mock OpenAI-compatible server for live-llm mode verification
        class _MockHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                msgs = req["messages"]
                has_docd = any(t["function"]["name"] == "docd_query" for t in req["tools"])
                tool_msgs = [m for m in msgs if m.get("role") == "tool"]

                if has_docd:
                    if len(tool_msgs) == 0:
                        msg = {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {"id": "c1", "type": "function", "function": {"name": "docd_query", "arguments": '{"query":"verify"}'}}
                            ],
                        }
                    elif len(tool_msgs) == 1:
                        msg = {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {"id": "c2", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"src/auth.ts","content":"export function verify() { return true; }\\n"}'}},
                                {"id": "c3", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"src/mirror.ts","content":"// UPDATED\\nexport function mirror() { return 1; }\\n"}'}},
                            ],
                        }
                    else:
                        msg = {"role": "assistant", "content": "Updated src/auth.ts and src/mirror.ts preserving idempotency."}
                    usage = {"prompt_tokens": 110, "completion_tokens": 40}
                else:
                    if len(tool_msgs) == 0:
                        msg = {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {"id": "b1", "type": "function", "function": {"name": "rg_search", "arguments": '{"pattern":"verify"}'}}
                            ],
                        }
                    elif len(tool_msgs) == 1:
                        msg = {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {"id": "b2", "type": "function", "function": {"name": "write_file", "arguments": '{"path":"src/auth.ts","content":"export function verify() { return true; }\\n"}'}},
                            ],
                        }
                    else:
                        msg = {"role": "assistant", "content": "Updated src/auth.ts."}
                    usage = {"prompt_tokens": 250, "completion_tokens": 60}

                body = json.dumps({"choices": [{"message": msg}], "usage": usage}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            live_res = run_ab_suite(
                [task],
                mode="live-llm",
                api_base=f"http://127.0.0.1:{port}/v1",
                api_key="test-key",
                model="mock-model",
            )
        finally:
            srv.shutdown()
            srv.server_close()

        row = live_res["tasks"][0]
        self.assertFalse(row["without_docd"]["quality"]["tests_passed"])
        self.assertTrue(row["with_docd"]["quality"]["tests_passed"])
        self.assertEqual(row["with_docd"]["quality"]["decision_reversals"], 0)
        self.assertLess(row["with_docd"]["tokens_in"], row["without_docd"]["tokens_in"])
        self.assertIn("src/mirror.ts", row["with_docd"]["diff_files"])

    def test_headless_bootstrap_and_sync_apply_mock_llm(self) -> None:
        class _DocMockHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                req = json.loads(self.rfile.read(length).decode("utf-8"))
                user_msg = req["messages"][1]["content"]
                payload = json.loads(user_msg)
                cid = payload["card_id"]
                if "existing_card" in payload:
                    content = (
                        f"---\nid: {cid}\ntitle: Updated {cid}\nkind: flow\n"
                        "watch:\n  - src/**\nverified_commit: null\n---\n\n"
                        "Updated invariant from diff.\n"
                    )
                else:
                    content = (
                        f"---\nid: {cid}\ntitle: {cid} Flow\nkind: {payload['kind']}\n"
                        f"watch: {json.dumps(payload['watch'])}\nverified_commit: null\n---\n\n"
                        "Initial architectural flow and verify steps.\n"
                    )
                body = json.dumps(
                    {
                        "choices": [{"message": {"content": f"```markdown\n{content}```"}}],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _DocMockHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            base = f"http://127.0.0.1:{port}/v1"
            boot_res = apply_bootstrap_llm(self.repo, top_n=1, api_base=base, api_key="k", model="m")
            self.assertEqual(boot_res["check_errors"], [])
            self.assertEqual(boot_res["stale_or_unverified"], 0)
            self.assertEqual(len(boot_res["created_cards"]), 1)

            # Mutate watched file so the created card becomes STALE, then sync
            (self.repo / "src" / "auth.ts").write_text("export function verify() { return 42; }\n", encoding="utf-8")
            _git(self.repo, "add", "src/auth.ts")
            _git(self.repo, "commit", "-m", "change auth")

            sync_res = apply_sync_llm(self.repo, api_base=base, api_key="k", model="m")
            self.assertEqual(sync_res["check_errors"], [])
            self.assertEqual(sync_res["stale_or_unverified"], 0)
            self.assertEqual(sync_res["updated_cards"], boot_res["created_cards"])
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
