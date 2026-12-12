# Security & Trust Model

`docd` is designed to operate safely on **untrusted repositories** (local clones, third-party open-source repos, CI pull requests, and containerized agent workflows).

## Threat Boundaries & Guarantees

| Threat Surface | Control Implemented | Where |
|---|---|---|
| **Arbitrary code execution** | `docd` never executes target repo code, build scripts, hooks, or compilers; parsing uses `yaml.safe_load` and `tree-sitter` C ASTs purely as passive data. | [store.py](docd/store.py), [ast_graph.py](docd/ast_graph.py) |
| **Git flag / option injection** | `verified_commit` values are strictly validated against `^[0-9a-fA-F]{7,40}$`; git commands separate options from paths with `--`. | [security.py](docd/security.py), [git_ops.py](docd/git_ops.py) |
| **Ripgrep flag injection (`--pre`)** | `rg` fallback invokes `--fixed-strings -- <term> <repo>`, preventing `-`-prefixed queries from being interpreted as ripgrep flags. | [index.py](docd/index.py), [ab_eval.py](docd/ab_eval.py) |
| **Path traversal & symlink escapes** | `watch` patterns forbid `..`, leading `/`, `-`, and git `:` magic prefixes; Markdown links, AST reads, and eval file reads verify `.resolve().is_relative_to(repo.resolve())`. | [security.py](docd/security.py), [store.py](docd/store.py), [ast_graph.py](docd/ast_graph.py) |
| **YAML / memory exhaustion** | Card files are capped at `128 KiB` and YAML frontmatter blocks at `16 KiB` before parsing. | [security.py](docd/security.py), [store.py](docd/store.py) |
| **SQL injection** | All SQLite `FTS5` and AST cache queries use parameterized bindings (`?`), never string interpolation. | [index.py](docd/index.py), [ast_graph.py](docd/ast_graph.py) |
| **Silent decision tampering** | `.docd/decisions.md` is append-only; `docd check` compares entries against `HEAD` and fails if any prior rule was altered or deleted. | [store.py](docd/store.py), [index.py](docd/index.py) |
| **LLM prompt injection & URLs** | Headless LLM/eval endpoints require `http://` or `https://` with explicit host; prompts explicitly mark retrieved code and cards as untrusted data. | [security.py](docd/security.py), [llm_runner.py](docd/llm_runner.py), [ab_eval.py](docd/ab_eval.py) |
| **Container privilege** | The official Docker image runs as non-root user `docd` (UID `10001`). | [Dockerfile](Dockerfile) |
| **Offline & zero-telemetry core** | `init`, `bootstrap`, `query`, `check`, `coverage`, `decide`, `stamp`, `map`, and `mcp` run 100% offline (`--network=none`) with bundled `tree-sitter` grammars and zero telemetry. | [pyproject.toml](pyproject.toml) |

## Default-Deny Mutation Policy

- Deterministic commands (`query`, `check`, `coverage`, `bootstrap`, `eval --mode offline-replay`) never mutate target source code or call external APIs.
- LLM-driven card generation (`bootstrap --apply`, `sync --apply`) is **opt-in**, requires an explicit API key, enforces card frontmatter/size envelopes, and runs `docd check` before returning.

## Reporting a Vulnerability

If you discover a security issue in `docd`, please avoid posting public exploit details on open issue trackers until a fix is available. Open a private security advisory on the GitHub repository once published, or contact the repository maintainer directly.
