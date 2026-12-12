# Detailed Architecture Specification: docd

This document details the architectural design, package decomposition, three-layer memory lifecycle, Git drift verification, AST signature pipeline, and security model of **docd**.

---

## 1. Core Principles & Repository Invariants

**docd** solves repository amnesia, stale documentation, and architectural decision reversals without maintaining bloated monolithic wikis or copying source symbols into prose.

```mermaid
graph TD
    subgraph Monolithic ["Traditional Wikis & Blind Agent Scans"]
        M1["Unbounded grep + full-file scans each session"]
        M2["Stale docs drifting behind code commits"]
        M3["Re-reading old PRDs or missing earlier decisions"]
        M4["Large markdown files breaking on concurrent edits"]
    end

    subgraph DocdModel ["docd Architecture"]
        D1["Sub-40 ms scoped retrieval via SQLite FTS5 + path globs"]
        D2["Git verified_commit + watch-glob drift verification"]
        D3["Append-only decisions.md tamper-checked against HEAD"]
        D4["Atomic <=150-line cards routed by MAP.md"]
    end

    style M1 fill:#22222e,stroke:#475569,color:#cbd5e1
    style M2 fill:#22222e,stroke:#475569,color:#cbd5e1
    style M3 fill:#22222e,stroke:#475569,color:#cbd5e1
    style M4 fill:#22222e,stroke:#475569,color:#cbd5e1
    style D1 fill:#1e3a5f,stroke:#38BDF8,stroke-width:2px,color:#fff
    style D2 fill:#1e3a5f,stroke:#38BDF8,stroke-width:2px,color:#fff
    style D3 fill:#1e3a5f,stroke:#6366F1,stroke-width:2px,color:#fff
    style D4 fill:#1e3a5f,stroke:#6366F1,stroke-width:2px,color:#fff
```

### Architectural Invariants

1. **Zero Symbol Duplication**: Source files, imports, and types are read and parsed live by **git**, **ripgrep**, and bundled **tree-sitter** C ASTs. Code structure is never mirrored in Markdown.
2. **Modular Scoped Truth**: .docd/ holds only non-derivable knowledge in <=80-line MAP.md routing, append-only decisions.md rules, and <=150-line cards (flow, boundary, invariant, runbook).
3. **Commit-Anchored Freshness**: Every card specifies watch: path globs and a verified_commit SHA. Git plumbing (git diff --name-only <sha> HEAD) detects only modified watched paths in milliseconds.
4. **AST Contract Filtering**: Optional --sig hashes extract exported/public definitions with offline tree-sitter parsers so internal refactors (*contract-unchanged*) are separated from public API shifts (*contract-changed*).
5. **Strict Branch & Shallow-Clone Safety**: git merge-base --is-ancestor flags cross-branch jumps (DIVERGED_BRANCH) and unresolvable SHAs (UNKNOWN_COMMIT) instead of silently passing broken history.
6. **Append-Only Decision Integrity**: decisions.md cannot be rewritten or deleted retroactively; docd check verifies prior records against HEAD. Replacing a rule uses --supersedes D-NNN, keeping full audit trails while hiding retired rules from docd query.
7. **Zero Target-Code Execution**: Target repo compilers, package managers, linters, and LSP servers are never executed. Only safe YAML (yaml.safe_load) and read-only AST parses run inside an unprivileged container.

---

## 2. Package Structure & Module Boundaries

The Python package (docd >= 3.11) separates security validation, Git plumbing, Markdown persistence, AST graphing, search/MCP serving, headless LLM automation, and evaluation:

```text
docd/
├── pyproject.toml                   # Package metadata & console entrypoint (docd)
├── Dockerfile                       # Unprivileged non-root runtime image (uid=10001)
├── SECURITY.md                      # Full threat model and containment guarantees
├── docd/
│   ├── cli.py                       # Subcommand parser & human / JSON output formatting
│   ├── store.py                     # Markdown/YAML card & append-only decisions.md store
│   ├── git_ops.py                   # Batched git plumbing (diff, merge-base, churn, log)
│   ├── index.py                     # SQLite FTS5 indexer, query ranker, drift check & stamp
│   ├── ast_graph.py                 # Polyglot tree-sitter AST extraction, PageRank & --sig hash
│   ├── bootstrap.py                 # Zero-LLM Day-0 structural map & hotspot ranker
│   ├── coverage.py                  # Tracked-file coverage % & uncovered churn hotspot ranker
│   ├── mcp_server.py                # Persistent stdio MCP server (7 tools via mcp>=2.0)
│   ├── llm_runner.py                # Optional OpenAI-compatible client for --apply card patching
│   ├── ab_eval.py                   # Paired offline-replay & live-llm A/B evaluation harness
│   ├── security.py                  # SHA regex, rg flag guards, symlink containment & YAML caps
│   └── harness/
│       ├── SKILL.md                 # Reusable agent skill contract
│       └── AGENTS.md                # Drop-in agent workflow snippet
├── benchmarks/                      # 12-repo scaling + standard & major-change A/B suites
└── tests/                           # Unit, MCP, mock-LLM, and adversarial security tests (19 tests)
```

---

## 3. Three-Layer Documentation Lifecycle

**docd** separates ephemeral planning specs from live architecture truth and raw source code:

| Layer | Location | What Belongs Here | Update Cadence |
|---|---|---|---|
| **Layer 1: Source Code** | src/, crates/, pkg/, ... | Functions, types, AST imports, call graphs. | Parsed on demand at **$0** by Git, ripgrep, and tree-sitter. |
| **Layer 2: Live Memory** | .docd/ (MAP.md, decisions.md, cards/*.md) | Cross-module flows, package boundaries, hidden invariants, active rules, verified runbooks. | Pinned to verified_commit; incrementally checked and patched via git diff. |
| **Layer 3: Planning History** | Optional PRDs, implementation plans & phase IDRs | Point-in-time feature specs and finished phase verification logs. | Frozen once shipped; durable invariants promote into .docd/. |

---

## 4. Retrieval, Drift & Decision Flow

```mermaid
graph LR
    Req["Query or CI Check"] --> Scope["Path-Glob & Decisions Matcher"]
    Req --> FTS["SQLite FTS5 BM25 Ranker"]
    Scope --> Cards[".docd/cards/*.md"]
    FTS --> Cards
    Cards --> Diff["Batched Git Diff + merge-base"]
    Diff --> Sig["Optional --sig AST Hash Filter"]
    Sig --> Resp["Structured JSON / MCP Payload"]

    style Req fill:#1e3a5f,stroke:#38BDF8,stroke-width:2px,color:#fff
    style Scope fill:#1b3830,stroke:#34d399,color:#fff
    style FTS fill:#1b3830,stroke:#34d399,color:#fff
    style Cards fill:#22222e,stroke:#6366F1,color:#fff
    style Diff fill:#22222e,stroke:#8B5CF6,color:#fff
    style Sig fill:#22222e,stroke:#8B5CF6,color:#fff
    style Resp fill:#1e3a5f,stroke:#38BDF8,stroke-width:2px,color:#fff
```

### Freshness State Machine

- **FRESH**: verified_commit is an ancestor of HEAD and no file matching watch: globs changed between verified_commit and working tree / HEAD.
- **STALE (contract-unchanged)**: Watched files changed inside function bodies or comments, while the exported AST public signature hash matched.
- **STALE (contract-changed)**: Watched files changed exported types, signatures, or imports.
- **DIVERGED_BRANCH / UNKNOWN_COMMIT**: Branch history rebased or shallow-cloned beyond verified_commit.
- **UNVERIFIED**: Card created without a valid verified_commit anchor.

---

## 5. Security Controls

Full details are documented in [SECURITY.md](../SECURITY.md):

- **Strict Git Argument & SHA Validation**: Only 7–40 hex SHA strings (^[0-9a-fA-F]{7,40}$) reach Git diff commands; rg --fixed-strings -- prevents pattern flag injection.
- **Path & Symlink Containment**: Every Markdown card link, watch: glob, and AST target path resolves strictly inside repository root boundaries.
- **Resource & Serialization Caps**: Rejects YAML frontmatter over 16 KiB and card files over 128 KiB via yaml.safe_load.
- **Network Isolation**: Core CLI workflows (init, bootstrap, query, check, decide, stamp, coverage, mcp) run under --network=none. Optional --apply LLM URLs validate strictly for http:// or https://.
