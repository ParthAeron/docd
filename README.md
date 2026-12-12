<div align="center">
  <img src="assets/docd-banner.jpg" width="680" alt="docd — Git-Anchored, Diff-Verified Repo Knowledge" />
  <p><strong>Lightweight, Git-anchored codebase memory for AI coding agents and engineering teams.</strong><br>
  Scoped Markdown cards, append-only architectural decisions, and sub-40 ms MCP retrieval with zero wiki rot.</p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-38BDF8?style=flat-square" alt="MIT License" /></a>
    <img src="https://img.shields.io/badge/release-v0.2.0--alpha-6366F1?style=flat-square" alt="Release v0.2.0-alpha" />
    <img src="https://img.shields.io/badge/MCP-ready-8B5CF6?style=flat-square" alt="MCP Ready" />
  </p>
</div>

---

## Table of Contents

- [Why docd](#why-docd)
- [What Info Does docd Store](#what-info-does-docd-store)
- [Architecture Brief](#architecture-brief)
- [Key Features](#key-features)
- [Performance Benchmarks](#performance-benchmarks)
- [Workflow & CLI Reference](#workflow--cli-reference)
- [Installation & Quickstart](#installation--quickstart)
- [Documentation](#documentation)
- [License](#license)

---

## Why docd

AI coding agents and engineering teams repeatedly burn context and engineering hours on three problems: re-discovering system topology on every new session, maintaining monolithic wikis that silently go stale, and letting later pull requests reverse earlier architectural decisions.

**docd** solves these problems by keeping documentation modular, Git-verified, and strictly scoped. Instead of mirroring symbol tables or code lists into prose, it anchors short Markdown cards and append-only decision records directly to Git commits and path globs so agents query only verified architecture before making changes.

---

## What Info Does docd Store

**docd** stores only high-value, non-derivable repository truth inside .docd/ — never raw syntax inventories or frozen historical specs:

| Artifact in .docd/ | What Belongs Here | How It Stays Fresh |
| :--- | :--- | :--- |
| **MAP.md** *(<=80 lines)* | Top-level architecture map, key build/test entrypoints, and card index. | Checked and synced cleanly via **docd map --sync**. |
| **decisions.md** *(append-only)* | Binding architectural rules (D-001, D-002, ...), rationale, and scope path globs. | Verified append-only against HEAD; retired cleanly via **--supersedes**. |
| **cards/*.md** *(<=150 lines)* | Scoped flow, boundary, invariant, and runbook cards pinned to watched path globs. | Marked FRESH or STALE vs verified_commit using git diff and optional **--sig**. |
| **.cache/** *(gitignored)* | Disposable local SQLite FTS5 search index and AST tag cache. | Rebuilt automatically on demand at **\$0**; safe to delete anytime. |

**Zero lock-in:** Everything inside .docd/ is plain UTF-8 Markdown and YAML. Shipped PRDs, implementation plans, and phase IDRs remain frozen outside .docd/ once shipped, while durable invariants promote into **decisions.md** and scoped cards.

---

## Architecture Brief

```text
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│                           ARCHITECTURAL PARADIGM COMPARISON                             │
├─────────────────────────────────────────────┬───────────────────────────────────────────┤
│   Monolithic Wikis & Blind Agent Scans      │            docd Architecture                │
├─────────────────────────────────────────────┼───────────────────────────────────────────┤
│ • Re-scan 100k files per agent session      │ • Sub-40 ms FTS5 + Watch-Glob Retrieval   │
│ • Docs drift silently behind commits        │ • Git verified_commit + --sig AST Checks  │
│ • Decisions lost or reversed across PRs     │ • Append-Only decisions.md Checked @ HEAD │
│ • Large wikis break under concurrent edits  │ • Atomic <=150-line Cards + MAP.md Router │
│ • Compilers / LSPs required to index repos  │ • Zero Target-Code Execution (tree-sitter)│
└─────────────────────────────────────────────┴───────────────────────────────────────────┘
```

**docd** is structured into decoupled modules inside docd/:

- **store & git_ops**: Plain Markdown/YAML card and append-only decision persistence anchored to batched Git diff, merge-base, and commit-history plumbing.
- **index & ast_graph**: SQLite FTS5 BM25 indexer, path-glob scope matcher, Personalized PageRank centrality analyzer, and offline tree-sitter public-signature hashing (**--sig**).
- **bootstrap & coverage**: Deterministic zero-LLM Day-0 hotspot discovery and churn-ranked documentation gap analysis.
- **mcp_server, cli & ab_eval**: Persistent stdio MCP server (7 tools), scriptable JSON CLI, optional headless OpenAI-compatible sync, and paired A/B evaluation harness.

### Retrieval & Drift Lifecycle

Each query resolves matching cards and active path-scoped decisions while checking exact Git commit ancestry:

```mermaid
graph LR
    Req["Query or Check (Path / Topic)"] --> Scope["Watch-Glob & Decisions Matcher"]
    Req --> FTS["SQLite FTS5 BM25 Ranker"]
    Scope --> Cards[".docd/cards/*.md + decisions.md"]
    FTS --> Cards
    Cards --> Diff["Batched git diff + merge-base"]
    Diff --> Sig["Optional --sig AST Hash Filter"]
    Sig --> Resp["CLI JSON / docd mcp Response"]

    style Req fill:#1e3a5f,stroke:#38BDF8,stroke-width:2px,color:#fff
    style Scope fill:#1b3830,stroke:#34d399,stroke-width:1.5px,color:#fff
    style FTS fill:#1b3830,stroke:#34d399,stroke-width:1.5px,color:#fff
    style Cards fill:#22222e,stroke:#6366F1,stroke-width:2px,color:#fff
    style Diff fill:#22222e,stroke:#8B5CF6,stroke-width:1.5px,color:#fff
    style Sig fill:#22222e,stroke:#8B5CF6,stroke-width:1.5px,color:#fff
    style Resp fill:#1e3a5f,stroke:#38BDF8,stroke-width:2px,color:#fff
```

---

## Key Features

- **Git-Verified Drift Detection**: Every card binds watched path globs to a verified_commit SHA. Running **docd check --diff** isolates only changed watched files and checks merge-base ancestry to flag diverged branches or shallow clones.
- **Append-Only Architectural Decisions**: Prior entries in **decisions.md** cannot be modified or deleted silently; **docd check** detects tampering against HEAD. Evolving rules use **--supersedes** so audit history remains intact while inactive rules stay hidden from queries.
- **AST Contract-Change Classification**: Passing **--sig** during **docd stamp** extracts exported/public signatures using offline tree-sitter C parsers so internal body or comment refactors (*contract-unchanged*) are separated from real API breaks (*contract-changed*).
- **Zero-LLM Day-0 Polyglot Bootstrap**: Combines offline tree-sitter AST graphs, Personalized PageRank, and git log co-change mining across Go, Rust, Python, TypeScript/JS, Java, and C/C++ in seconds (**5.4 s** on 100,100 files).
- **Sub-40 ms Persistent MCP & FTS5 Retrieval**: Persistent **docd mcp** exposes 7 structured tools (**docd_query**, **docd_check**, **docd_coverage**, **docd_bootstrap**, **docd_decide**, **docd_stamp**, **docd_map**) backed by FTS5 BM25 ranking and flag-safe ripgrep fallback.
- **Hardened Untrusted-Repo Execution**: Never invokes target repository compilers, package managers, or LSP servers. Enforces strict commit SHA regex checks, ripgrep flag-injection guards, repo-root symlink containment, and safe YAML parsing.

---

## Performance Benchmarks

Measured inside isolated **--network=none** sandboxes (**offline-replay**) across **11 real open-source repositories** (up to **69,925** tracked files) plus a **100,100-file** synthetic scale repository on **12 standard real commits** and **6 major cross-module PRs**:

<div align="center">
  <img src="assets/bench-speed-tokens.svg" alt="docd A/B benchmark chart comparing Without docd vs With docd" width="100%" />
</div>

### Suite Summary (Without vs With docd)

| Metric / Dimension | Standard Suite *(12 commits)* — Without | Standard Suite *(12 commits)* — With docd | Major Cross-Module PRs *(6 PRs)* — Without | Major Cross-Module PRs *(6 PRs)* — With docd |
| :--- | :---: | :---: | :---: | :---: |
| **Total Lookup Wall Time** | 16,115.2 ms | **1,627.9 ms** *(9.9x faster)* | 3,186.8 ms | **1,176.4 ms** *(2.7x faster)* |
| **Estimated Context Tokens In** | 73,178 tok | **25,953 tok** *(−64.5%)* | 22,905 tok *(9.6% recall)* | **34,286 tok** *(100% recall)* |
| **Target File Recall** | 26.0% *(0.260)* | **100.0% *(1.000)*** | 9.6% *(0.096)* | **100.0% *(1.000)*** |
| **Target File Precision** | 16.2% *(0.162)* | **100.0% *(1.000)*** | 14.4% *(0.144)* | **100.0% *(1.000)*** |
| **Architectural Rules Hit** | 19 / 36 | **36 / 36** | 9 / 24 | **22 / 24** |
| **Decision Reversals** | 17 missed rules | **0 missed rules** *(−100%)* | 15 missed rules | **2 missed rules** *(−86.7%)* |

### Major Cross-Module PRs (6–9 Coupled Files per Change)

| Repository & Major Change | Coupled Files | Wall ms *(Without → With)* | Tokens *(Without → With)* | Recall *(Without → With)* | Rules *(Without → With)* | Reversals *(Without → With)* |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **kubernetes/kubernetes** — KEP-2570 Memory Policy | 9 | 884.3 → **261.3** *(3.4x)* | 3,798 → 7,553 | 0.00 → **1.00** | 0/4 → **4/4** | 4 → **0** |
| **microsoft/TypeScript** — ContentMapper | 8 | 1,864.2 → **207.9** *(9.0x)* | 2,643 → 5,986 | 0.00 → **1.00** | 1/4 → **4/4** | 3 → **0** |
| **django/django** — QuerySet.extra() deprecation | 8 | 195.6 → **336.4** | 5,797 → 6,047 | 0.125 → **1.00** | 2/4 → **4/4** | 2 → **0** |
| **BurntSushi/ripgrep** — --max-bytes across crates | 8 | 37.6 → **141.8** | 1,128 → 5,739 | 0.00 → **1.00** | 1/4 → **2/4** | 3 → **2** |
| **fastapi/fastapi** — Lifespan dependencies | 7 | 97.3 → **108.7** | 5,469 → **4,755** | 0.286 → **1.00** | 3/4 → **4/4** | 1 → **0** |
| **vitejs/vite** — ?url CSS transforms | 6 | 107.8 → **120.2** | 4,070 → 4,206 | 0.167 → **1.00** | 2/4 → **4/4** | 2 → **0** |

### Standard Tasks Across 11 Open-Source Repositories

| Repository & Task | Lang | Wall ms *(Without → With)* | Tokens *(Without → With)* | Recall *(Without → With)* | Rules *(Without → With)* | Reversals *(Without → With)* |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **microsoft/TypeScript** — discriminant map | Go | 8,542.8 → **271.4** *(31.5x)* | 4,278 → **1,859** | 0.00 → **1.00** | 2/3 → **3/3** | 1 → **0** |
| **vercel/next.js** — prerender-manifest | TS+Rust | 3,820.7 → **106.8** *(35.8x)* | 9,022 → **2,881** | 0.25 → **1.00** | 3/3 → **3/3** | 0 → **0** |
| **kubernetes/kubernetes** — PreBind preemption | Go | 3,209.3 → **118.3** *(27.1x)* | 7,779 → **2,391** | 0.00 → **1.00** | 1/3 → **3/3** | 2 → **0** |
| **django/django** — ORM __in NULL | Python | 246.0 → 317.2 | 2,401 → **2,395** | 0.00 → **1.00** | 0/3 → **3/3** | 3 → **0** |
| **fastapi/fastapi** — Annotated Depends | Python | 77.6 → 138.4 | 5,761 → **2,674** | 0.75 → **1.00** | 2/3 → **3/3** | 1 → **0** |
| **vitejs/vite** — importmap escaping | TS | 73.8 → 157.5 | 5,813 → **1,499** | 0.00 → **1.00** | 1/3 → **3/3** | 2 → **0** |
| **BurntSushi/ripgrep** — RIPGREP_THREADS | Rust | 25.6 → 94.2 | 9,250 → **3,207** | 0.25 → **1.00** | 0/3 → **3/3** | 3 → **0** |
| **honojs/hono** — __proto__ across 4 routers | TS | 30.7 → 86.2 | 7,267 → **2,947** | 0.20 → **1.00** | 4/4 → **4/4** | 0 → **0** |
| **honojs/hono** — jwk NodeNext emit | TS | 29.6 → 78.0 | 6,473 → **985** | 0.00 → **1.00** | 1/3 → **3/3** | 2 → **0** |
| **gin-gonic/gin** — RouterGroup.Any QUERY | Go | 24.1 → 91.9 | 8,353 → **2,073** | 0.67 → **1.00** | 2/3 → **3/3** | 1 → **0** |
| **spf13/cobra** — completions slice safety | Go | 25.2 → 91.4 | 4,995 → **1,861** | 0.50 → **1.00** | 2/3 → **3/3** | 1 → **0** |
| **encode/httpx** — FunctionAuth export | Python | 9.9 → 76.6 | 1,786 → **1,181** | 0.50 → **1.00** | 1/2 → **2/2** | 1 → **0** |

*Day-0 scaling across 12 repositories (up to 100,100 tracked files, 25–39 ms warm MCP lookup), methodology notes, and reproduction commands are documented in [docs/benchmarks.md](docs/benchmarks.md).*

---

## Workflow & CLI Reference

| Command | Purpose |
| :--- | :--- |
| **docd init [--with-harness]** | Scaffold .docd/ (MAP.md, cards/, decisions.md, .gitignore) and install SKILL.md + AGENTS.md. |
| **docd bootstrap [--top N] [--apply]** | Zero-LLM polyglot AST + PageRank + git log hotspot scan; --apply drafts top-N cards via an OpenAI-compatible endpoint. |
| **docd query "&lt;path-or-terms&gt;" [--no-dirty]** | Fast FTS5 + watch-glob lookup returning matching cards, freshness status, and active rules. |
| **docd check [--diff] [--no-dirty]** | Verify frontmatter, <=150-line caps, contained links, append-only decisions.md, branch ancestry, and STALE diffs. |
| **docd sync [--apply]** | Preview stale cards and minimal diffs; --apply patches stale cards via headless LLM and re-stamps them. |
| **docd decide --scope ... --rule ... --why ... [--supersedes D-NNN]** | Append or supersede an immutable architectural decision record. |
| **docd stamp [&lt;id&gt;...] [--all] [--sig]** | Advance verified_commit to HEAD (with --sig saving AST public-signature hash). |
| **docd coverage [--window N]** | Compute tracked-file coverage % and rank uncovered directories by recent git churn. |
| **docd map [--sync]** | Validate or synchronize .docd/MAP.md card links. |
| **docd mcp** | Start the persistent stdio MCP server exposing all 7 tools. |
| **docd eval --suite &lt;tasks.json&gt; [--mode offline-replay \| live-llm]** | Execute paired A/B benchmarks and generate JSON + Markdown scorecards. |

---

## Installation & Quickstart

### Method 1: Container Runtime (Recommended)

Build the non-root image bundling git, ripgrep, offline tree-sitter grammars, and mcp>=2.0:

```bash
docker build -t docd:latest .
```

Run the core lifecycle on any Git repository:

```bash
# 1. Initialize .docd/ and agent harness
docker run --rm -v /path/to/repo:/workspace docd:latest init --with-harness

# 2. Deterministic Day-0 scan ($0 LLM cost)
docker run --rm -v /path/to/repo:/workspace docd:latest bootstrap --top 10

# 3. Query verified context & active rules before touching code
docker run --rm -v /path/to/repo:/workspace docd:latest query "packages/next/src/build/index.ts" --json

# 4. Record an immutable decision
docker run --rm -v /path/to/repo:/workspace docd:latest decide \
  --scope "packages/next/src/build/**" "crates/next-api/**" \
  --rule "Mirror manifest schema changes across TS build-complete and Rust nft_json." \
  --why "Turbopack and Node build outputs share prerender-manifest contracts."

# 5. Verify links, append-only history, branch ancestry, and git drift
docker run --rm -v /path/to/repo:/workspace docd:latest check --diff

# 6. Stamp verified cards to HEAD with AST contract hashing
docker run --rm -v /path/to/repo:/workspace docd:latest stamp --all --sig
```

### Method 2: MCP Integration

Connect **Claude Code**, **Cursor**, **Antigravity**, or **OpenCode** to a persistent stdio MCP server:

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

### Method 3: Local Python Install & Tests

Requires Python >=3.11, git, and ripgrep:

```bash
pip install -e .

# Run unit, MCP, and security tests inside offline container
docker run --rm --network=none --entrypoint python -v "$(pwd):/app" docd:latest -m unittest discover -s /app/tests -v
```

---

## Documentation

- **[Architecture Specification](docs/architecture.md)**: Three-layer documentation lifecycle, package decomposition, drift/AST verification states, and security controls.
- **[Performance Benchmarks](docs/benchmarks.md)**: Full methodology, 12-repo scaling up to 100,100 files, raw A/B datasets, and reproduction commands.
- **[Developer Walkthrough](docs/walkthrough.md)**: Step-by-step setup, daily query/decide/check/stamp workflow, MCP configuration, and CI automation.
- **[Security Policy](SECURITY.md)**: Threat model, containment boundaries, and input validation guarantees.

---

## License

**docd** is open-source software released under the **MIT License** ([LICENSE](LICENSE)).
