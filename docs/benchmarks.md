# Performance Benchmarks & Verification Guide: docd

This document covers methodology, empirical results across **11 open-source repositories** (up to **69,925** files) plus a **100,100-file scale fixture**, and instructions for reproducing every measurement cleanly inside Docker.

---

## 1. Benchmark Methodology (offline-replay)

Paired evaluations run in isolated cloned sandboxes inside the docd container (--network=none) from real parent commit states (base_commit):

- **Arm A (Without docd)**: Simulates typical coding-agent discovery using ripgrep keyword searches (--fixed-strings) followed by bounded reads of candidate matches (_read_snippet), measuring wall time, estimated input context tokens (chars / 4), tool calls, target file recall/precision, and architectural rules missed.
- **Arm B (With docd)**: Initializes and queries a persistent RepoSession (docd_query / FTS5 + watch-glob + active decision rules), then inspects only the scoped target files surfaced by matching cards and active decisions.
- **Live LLM Evaluation**: Running docd eval --mode live-llm measures live completion tokens, API latency, and target test-suite verification.

---

## 2. Suite Aggregate Results (Without vs With docd)

| Benchmark Suite | Tasks | Wall ms *(Without → With)* | Est. Tokens *(Without → With)* | File Recall *(Without → With)* | File Precision *(Without → With)* | Decision Reversals *(Without → With)* |
|---|---:|---:|---:|---:|---:|---:|
| **Standard Real-Commit Suite** | 12 | 16,115.2 → **1,627.9** *(9.9× faster)* | 73,178 → **25,953** *(−64.5%)* | 0.260 → **1.000** | 0.162 → **1.000** | 17 → **0** *(−100%)* |
| **Major Cross-Module PR Suite** | 6 | 3,186.8 → **1,176.4** *(2.7× faster)* | 22,905 → **34,286** | 0.096 → **1.000** | 0.144 → **1.000** | 15 → **2** *(−86.7%)* |

**Why baseline tokens are smaller on Major Cross-Module PRs**: Without docd, keyword search scored **0.00 target file recall** on Kubernetes KEP-2570, TypeScript ContentMapper, and ripgrep --max-bytes — reading almost none of the 8–9 coupled files (0.096 average recall overall). **docd** retrieved **100%** of coupled files across all 6 multi-module PRs (1.000 recall and 1.000 precision) while cutting missed architectural rules from **15 → 2**.

---

## 3. Major Cross-Module PRs (6–9 Coupled Files per Task)

Source artifact: [major_change_results.json](../benchmarks/results/major_change_results.json) · [major_change_scorecard.md](../benchmarks/results/major_change_scorecard.md)

| Repository & Task | Files | Arm | Wall (ms) | Est. Tokens In | Tools | File Recall | Precision | Rules Hit | Reversals |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **kubernetes/kubernetes** (KEP-2570 Memory Policy) | 9 | without | 884.31 | 3,798 | 5 | 0.000 | 0.000 | 0/4 | 4 |
| **kubernetes/kubernetes** (KEP-2570 Memory Policy) | 9 | **with docd** | **261.32** | 7,553 | 11 | **1.000** | **1.000** | **4/4** | **0** |
| **microsoft/TypeScript** (ContentMapper) | 8 | without | 1,864.16 | 2,643 | 6 | 0.000 | 0.000 | 1/4 | 3 |
| **microsoft/TypeScript** (ContentMapper) | 8 | **with docd** | **207.94** | 5,986 | 10 | **1.000** | **1.000** | **4/4** | **0** |
| **django/django** (QuerySet.extra() Deprecation) | 8 | without | 195.58 | 5,797 | 8 | 0.125 | 0.167 | 2/4 | 2 |
| **django/django** (QuerySet.extra() Deprecation) | 8 | **with docd** | 336.36 | 6,047 | 10 | **1.000** | **1.000** | **4/4** | **0** |
| **BurntSushi/ripgrep** (--max-bytes Flag) | 8 | without | 37.58 | 1,128 | 3 | 0.000 | 0.000 | 1/4 | 3 |
| **BurntSushi/ripgrep** (--max-bytes Flag) | 8 | **with docd** | 141.83 | 5,739 | 10 | **1.000** | **1.000** | **2/4** | **2** |
| **fastapi/fastapi** (Lifespan Dependencies) | 7 | without | 97.33 | 5,469 | 6 | 0.286 | 0.500 | 3/4 | 1 |
| **fastapi/fastapi** (Lifespan Dependencies) | 7 | **with docd** | 108.69 | **4,755** | 9 | **1.000** | **1.000** | **4/4** | **0** |
| **vitejs/vite** (?url CSS Plugin Transforms) | 6 | without | 107.79 | 4,070 | 7 | 0.167 | 0.200 | 2/4 | 2 |
| **vitejs/vite** (?url CSS Plugin Transforms) | 6 | **with docd** | 120.21 | 4,206 | 8 | **1.000** | **1.000** | **4/4** | **0** |

---

## 4. Standard Tasks Across 11 Open-Source Repositories

Source artifact: [ab_results.json](../benchmarks/results/ab_results.json) · [ab_scorecard.md](../benchmarks/results/ab_scorecard.md)

| Task | Lang | Arm | Wall (ms) | Est. Tokens In | Tools | File Recall | Precision | Rules Hit | Reversals |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| **microsoft/TypeScript** (discriminant map) | go | without | 8,542.78 | 4,278 | 7 | 0.000 | 0.000 | 2/3 | 1 |
| **microsoft/TypeScript** (discriminant map) | go | **with docd** | **271.36** | **1,859** | 4 | **1.000** | **1.000** | **3/3** | **0** |
| **vercel/next.js** (prerender-manifest) | ts+rust | without | 3,820.66 | 9,022 | 11 | 0.250 | 0.111 | 3/3 | 0 |
| **vercel/next.js** (prerender-manifest) | ts+rust | **with docd** | **106.77** | **2,881** | 6 | **1.000** | **1.000** | **3/3** | **0** |
| **kubernetes/kubernetes** (PreBind preemption) | go | without | 3,209.34 | 7,779 | 8 | 0.000 | 0.000 | 1/3 | 2 |
| **kubernetes/kubernetes** (PreBind preemption) | go | **with docd** | **118.32** | **2,391** | 5 | **1.000** | **1.000** | **3/3** | **0** |
| **django/django** (ORM __in NULL) | python | without | 245.98 | 2,401 | 5 | 0.000 | 0.000 | 0/3 | 3 |
| **django/django** (ORM __in NULL) | python | **with docd** | 317.17 | **2,395** | 5 | **1.000** | **1.000** | **3/3** | **0** |
| **fastapi/fastapi** (Annotated Depends) | python | without | 77.64 | 5,761 | 7 | 0.750 | 0.600 | 2/3 | 1 |
| **fastapi/fastapi** (Annotated Depends) | python | **with docd** | 138.43 | **2,674** | 6 | **1.000** | **1.000** | **3/3** | **0** |
| **vitejs/vite** (importmap escape) | typescript | without | 73.81 | 5,813 | 6 | 0.000 | 0.000 | 1/3 | 2 |
| **vitejs/vite** (importmap escape) | typescript | **with docd** | 157.52 | **1,499** | 4 | **1.000** | **1.000** | **3/3** | **0** |
| **BurntSushi/ripgrep** (RIPGREP_THREADS) | rust | without | 25.57 | 9,250 | 10 | 0.250 | 0.125 | 0/3 | 3 |
| **BurntSushi/ripgrep** (RIPGREP_THREADS) | rust | **with docd** | 94.21 | **3,207** | 6 | **1.000** | **1.000** | **3/3** | **0** |
| **honojs/hono** (__proto__ across 4 routers) | typescript | without | 30.68 | 7,267 | 10 | 0.200 | 0.125 | 4/4 | 0 |
| **honojs/hono** (__proto__ across 4 routers) | typescript | **with docd** | 86.22 | **2,947** | 7 | **1.000** | **1.000** | **4/4** | **0** |
| **honojs/hono** (jwk NodeNext emit) | typescript | without | 29.58 | 6,473 | 11 | 0.000 | 0.000 | 1/3 | 2 |
| **honojs/hono** (jwk NodeNext emit) | typescript | **with docd** | 78.02 | **985** | 4 | **1.000** | **1.000** | **3/3** | **0** |
| **gin-gonic/gin** (RouterGroup.Any QUERY) | go | without | 24.11 | 8,353 | 9 | 0.667 | 0.286 | 2/3 | 1 |
| **gin-gonic/gin** (RouterGroup.Any QUERY) | go | **with docd** | 91.86 | **2,073** | 5 | **1.000** | **1.000** | **3/3** | **0** |
| **spf13/cobra** (completions slice safety) | go | without | 25.22 | 4,995 | 7 | 0.500 | 0.200 | 2/3 | 1 |
| **spf13/cobra** (completions slice safety) | go | **with docd** | 91.43 | **1,861** | 4 | **1.000** | **1.000** | **3/3** | **0** |
| **encode/httpx** (FunctionAuth export) | python | without | 9.85 | 1,786 | 3 | 0.500 | 0.500 | 1/2 | 1 |
| **encode/httpx** (FunctionAuth export) | python | **with docd** | 76.61 | **1,181** | 3 | **1.000** | **1.000** | **2/2** | **0** |

---

## 5. Day-0 Repo Scaling (66 to 100,100 Tracked Files)

Measured with benchmarks/run_large_benchmarks.py (parse budget capped at 1,500 AST files per scan; 10 seeded hotspot cards):

| Repository | Stack | Files | AST Parsed | Day-0 bootstrap | coverage Scan | check (10 cards) | Warm RepoSession Query | Top Auto-Detected Hotspots |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **synthetic-100k** | Python | 100,100 | 1,500 | **5,412.9 ms** | 474.6 ms | 201.6 ms | **25.2–39.1 ms** *(MCP 100 cards)* | services/svc-017, services/svc-083, services/svc-000 |
| **microsoft/TypeScript** | Go (tsc) | 69,925 | 484 | **8,862.4 ms** | 676.8 ms | 222.9 ms | **3.5 ms** | tsc/internal, tsc/testdata, packages/typescript |
| **vercel/next.js** | TS + Rust | 37,165 | 1,500 | **6,580.2 ms** | 322.1 ms | 460.9 ms | 344.1 ms *(w/ dirty scan)* | turbopack/crates, test/e2e, packages/next |
| **kubernetes/kubernetes** | Go | 32,119 | 917 | **6,910.5 ms** | 175.1 ms | 216.7 ms | 218.8 ms *(w/ dirty scan)* | pkg/kubelet, staging/src, pkg/scheduler |
| **django/django** | Python | 7,109 | 1,500 | **7,675.3 ms** | 79.0 ms | 94.4 ms | **61.7 ms** | django/contrib, django/utils, django/db |
| **fastapi/fastapi** | Python | 3,298 | 1,243 | **3,493.2 ms** | 37.0 ms | 37.4 ms | **3.6 ms** | fastapi, tests, tests/test_tutorial |
| **vitejs/vite** | TypeScript | 3,036 | 880 | **1,315.6 ms** | 31.8 ms | 47.3 ms | **25.9 ms** | packages/vite, playground/html, packages/create-vite |
| **honojs/hono** | TypeScript | 559 | 391 | **2,240.0 ms** | 23.0 ms | 30.4 ms | **3.6 ms** | src, src/middleware, src/jsx |
| **BurntSushi/ripgrep** | Rust | 231 | 106 | **1,037.4 ms** | 11.6 ms | 28.0 ms | **22.1 ms** | crates/core, crates/ignore, crates/printer |
| **gin-gonic/gin** | Go | 130 | 99 | **577.6 ms** | 12.2 ms | 23.1 ms | **3.8 ms** | ., binding, render |
| **encode/httpx** | Python | 125 | 60 | **405.0 ms** | 11.5 ms | 24.6 ms | **3.6 ms** | httpx, tests, . |
| **spf13/cobra** | Go | 66 | 36 | **323.5 ms** | 9.3 ms | 20.1 ms | **3.3 ms** | ., doc, site/content |

---

## 6. How to Reproduce

Run all tests or execute the A/B harnesses inside an isolated --network=none container:

```bash
# 1. Build runtime image
docker build -t docd:latest .

# 2. Run unit, MCP, and adversarial security tests
docker run --rm --network=none --entrypoint python -v "$(pwd):/app" docd:latest -m unittest discover -s /app/tests -v

# 3. Run paired A/B evaluation suite (requires target repos mounted under /bench)
docker run --rm --network=none --entrypoint python -v docd-bench:/bench -v "$(pwd):/app" docd:latest /app/benchmarks/run_large_benchmarks.py
docker run --rm --network=none --entrypoint python -v docd-bench:/bench -v "$(pwd):/app" docd:latest /app/benchmarks/run_major_benchmarks.py
```
