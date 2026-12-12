# `docd` Multi-Repo A/B Benchmark Scorecard (offline-replay)

| Task | Lang | Arm | Wall (ms) | Tokens In | Tools | File Recall | Rules Hit | Reversals |
|---|---|---|---:|---:|---:|---:|---:|---:|
| hono-router-proto | typescript | without | 30.68 | 7267 | 10 | 0.2 | 4/4 | 0 |
| hono-router-proto | typescript | with docd | 86.22 | 2947 | 7 | 1.0 | 4/4 | 0 |
| hono-jwk-nodenext | typescript | without | 29.58 | 6473 | 11 | 0.0 | 1/3 | 2 |
| hono-jwk-nodenext | typescript | with docd | 78.02 | 985 | 4 | 1.0 | 3/3 | 0 |
| vite-importmap-escape | typescript | without | 73.81 | 5813 | 6 | 0.0 | 1/3 | 2 |
| vite-importmap-escape | typescript | with docd | 157.52 | 1499 | 4 | 1.0 | 3/3 | 0 |
| httpx-auth-export | python | without | 9.85 | 1786 | 3 | 0.5 | 1/2 | 1 |
| httpx-auth-export | python | with docd | 76.61 | 1181 | 3 | 1.0 | 2/2 | 0 |
| fastapi-annotated-deps | python | without | 77.64 | 5761 | 7 | 0.75 | 2/3 | 1 |
| fastapi-annotated-deps | python | with docd | 138.43 | 2674 | 6 | 1.0 | 3/3 | 0 |
| cobra-completions-slice | go | without | 25.22 | 4995 | 7 | 0.5 | 2/3 | 1 |
| cobra-completions-slice | go | with docd | 91.43 | 1861 | 4 | 1.0 | 3/3 | 0 |
| gin-routergroup-query | go | without | 24.11 | 8353 | 9 | 0.667 | 2/3 | 1 |
| gin-routergroup-query | go | with docd | 91.86 | 2073 | 5 | 1.0 | 3/3 | 0 |
| ripgrep-threads-env | rust | without | 25.57 | 9250 | 10 | 0.25 | 0/3 | 3 |
| ripgrep-threads-env | rust | with docd | 94.21 | 3207 | 6 | 1.0 | 3/3 | 0 |
| django-in-null | python | without | 245.98 | 2401 | 5 | 0.0 | 0/3 | 3 |
| django-in-null | python | with docd | 317.17 | 2395 | 5 | 1.0 | 3/3 | 0 |
| nextjs-prerender-manifest | typescript+rust | without | 3820.66 | 9022 | 11 | 0.25 | 3/3 | 0 |
| nextjs-prerender-manifest | typescript+rust | with docd | 106.77 | 2881 | 6 | 1.0 | 3/3 | 0 |
| k8s-prebind-preemption | go | without | 3209.34 | 7779 | 8 | 0.0 | 1/3 | 2 |
| k8s-prebind-preemption | go | with docd | 118.32 | 2391 | 5 | 1.0 | 3/3 | 0 |
| typescript-discriminant-map | go | without | 8542.78 | 4278 | 7 | 0.0 | 2/3 | 1 |
| typescript-discriminant-map | go | with docd | 271.36 | 1859 | 4 | 1.0 | 3/3 | 0 |

## Aggregate Summary
- **Decision reversals:** 17 -> 0 (100.0% reduction)
- **Context tokens in:** 73178 -> 25953 (64.5% reduction)
- **Average file recall:** 0.26 -> 1.0
- **Total wall time:** 16115.22 ms -> 1627.92 ms
