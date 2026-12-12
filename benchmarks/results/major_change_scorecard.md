# `docd` Multi-Repo A/B Benchmark Scorecard (offline-replay)

| Task | Lang | Arm | Wall (ms) | Tokens In | Tools | File Recall | Rules Hit | Reversals |
|---|---|---|---:|---:|---:|---:|---:|---:|
| k8s-kep2570-memory-policy | go | without | 884.31 | 3798 | 5 | 0.0 | 0/4 | 4 |
| k8s-kep2570-memory-policy | go | with docd | 261.32 | 7553 | 11 | 1.0 | 4/4 | 0 |
| typescript-content-mapper | go | without | 1864.16 | 2643 | 6 | 0.0 | 1/4 | 3 |
| typescript-content-mapper | go | with docd | 207.94 | 5986 | 10 | 1.0 | 4/4 | 0 |
| fastapi-lifespan-deps | python | without | 97.33 | 5469 | 6 | 0.286 | 3/4 | 1 |
| fastapi-lifespan-deps | python | with docd | 108.69 | 4755 | 9 | 1.0 | 4/4 | 0 |
| django-queryset-extra-dep | python | without | 195.58 | 5797 | 8 | 0.125 | 2/4 | 2 |
| django-queryset-extra-dep | python | with docd | 336.36 | 6047 | 10 | 1.0 | 4/4 | 0 |
| vite-css-url-transforms | typescript | without | 107.79 | 4070 | 7 | 0.167 | 2/4 | 2 |
| vite-css-url-transforms | typescript | with docd | 120.21 | 4206 | 8 | 1.0 | 4/4 | 0 |
| ripgrep-max-bytes | rust | without | 37.58 | 1128 | 3 | 0.0 | 1/4 | 3 |
| ripgrep-max-bytes | rust | with docd | 141.83 | 5739 | 10 | 1.0 | 2/4 | 2 |

## Aggregate Summary
- **Decision reversals:** 15 -> 2 (86.7% reduction)
- **Context tokens in:** 22905 -> 34286 (-49.7% reduction)
- **Average file recall:** 0.096 -> 1.0
- **Total wall time:** 3186.75 ms -> 1176.35 ms
