## Repository Context & Architecture Memory (`docd`)

- Before changing architecture or unfamiliar modules, run `docd query "<file-or-topic>" --json` (fallback without CLI: read `.docd/MAP.md` and `.docd/decisions.md`).
- Obey all matching **Active Decisions** in `.docd/decisions.md`. Never edit or delete prior decision entries; use `docd decide` (with `--supersedes` if replacing one).
- Never trust a `STALE` card blindly: run `docd check --diff` to inspect only watched file changes since `verified_commit`.
- Before finishing a code task, run `docd check --diff`, patch any dirtied cards (keeping each `<=150` lines), run `docd stamp <card>`, and verify `docd check` exits `0`.
