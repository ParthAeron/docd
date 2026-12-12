# Developer & Agent Walkthrough: docd

This guide explains how **docd** fits into day-to-day engineering work, how architectural decisions prevent regressions, and how to connect AI coding agents via MCP or agent skills.

---

## 1. Day-0 Repository Setup ($0 LLM Cost)

Initialize .docd/ and scan AST centrality plus git log co-change hotspots on any Git repository:

```bash
# Create .docd/ layout (MAP.md, cards/, decisions.md, .gitignore)
# and install .agents/skills/docd/SKILL.md + AGENTS.md snippet
docd init --with-harness

# Deterministically discover the top 10 structural + high-churn subsystems
docd bootstrap --top 10
```

Inspect generated candidates in .docd/MAP.md, refine card text to capture **cross-module invariants, data flows, boundaries, and verify commands** (up to 150 lines per card), and anchor verified cards to HEAD:

```bash
docd stamp --all --sig
```

---

## 2. Querying Before Changing Code

Before modifying an unfamiliar module or planning a multi-file change, query **docd** by path or topic:

```bash
docd query "packages/next/src/build/index.ts" --json
```

The response includes:
- Matching .docd/cards/*.md entries ranked by watch: path match + SQLite FTS5 BM25
- Live Git freshness state (FRESH, STALE, DIVERGED_BRANCH, or UNVERIFIED)
- Every active decision in .docd/decisions.md whose scope: covers matched paths (retired superseded rules stay hidden)

---

## 3. Recording & Superseding Architectural Decisions

When your team establishes a cross-cutting constraint, append it to .docd/decisions.md:

```bash
docd decide \
  --scope "packages/next/src/build/**" "crates/next-api/**" \
  --rule "Mirror prerender manifest schema changes across TS build-complete and Rust nft_json." \
  --why "Turbopack Rust next-api and Node builds share manifest contracts."
```

Because decisions.md is strictly **append-only** (tamper-checked against HEAD by docd check), agents cannot silently erase prior rules. When architecture genuinely evolves, supersede the old entry explicitly:

```bash
docd decide \
  --scope "src/router/**" \
  --rule "All router strategies must enforce identical __proto__ parameter rejections." \
  --why "SmartRouter falls back across implementations dynamically." \
  --supersedes D-001
```

---

## 4. Drift Verification & CI Gatekeeping

Run verification before committing or inside a CI check step:

```bash
# Check links, <=150 line limits, append-only rules, branch ancestry, and STALE diffs
docd check --diff

# Check which active directories lack card coverage
docd coverage --window 200
```

When --sig was used during docd stamp, docd check --diff distinguishes internal function-body edits (*contract-unchanged*) from exported API/type signature edits (*contract-changed*). Once drifted cards are reviewed or patched, re-stamp:

```bash
docd stamp --all --sig
```

---

## 5. Connecting AI Coding Agents (MCP & Harness)

Configure **Claude Code**, **Cursor**, **Antigravity**, or **OpenCode** with the persistent docd mcp server for sub-40 ms warm lookups:

```json
{
  "mcpServers": {
    "docd": {
      "command": "docker",
      "args": ["run", "--rm", "-i", "-v", "/path/to/repo:/workspace", "docd:latest", "mcp"]
    }
  }
}
```

Available MCP tools: docd_query, docd_check, docd_coverage, docd_bootstrap, docd_decide, docd_stamp, docd_map.

---

## 6. Optional Headless LLM Maintenance

Teams wanting automated Day-0 drafting or stale-card patching in CI can configure an OpenAI-compatible endpoint and pass --apply:

```bash
export OPENAI_API_KEY="..."
docd bootstrap --top 5 --apply
docd sync --apply
```
