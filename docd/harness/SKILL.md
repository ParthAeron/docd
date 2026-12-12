---
name: docd
description: Query and maintain git-anchored `.docd/` repository cards and append-only architectural decisions. Use when starting tasks in a repo with `.docd/`, checking stale docs after code edits, or recording binding architectural constraints.
license: MIT
compatibility: all
---

# `docd` Agent Workflow

> `.docd/` stores **only non-derivable knowledge**: cross-module flows, invariants, boundaries, coupling warnings, verify commands, and append-only architectural decisions. Never duplicate code structure or symbol lists.

## 1. Before Editing or Exploring Blindly
1. Call `docd_query` (via `docd mcp`) or run `docd query "<file-or-topic>" --json` (fallback without CLI: read `.docd/MAP.md` directly).
2. Read returned **Active Decisions** — treat them as hard constraints.
3. Check each card's `freshness.status`:
   - `FRESH`: trust immediately; skip redundant repo-wide searches.
   - `STALE`: check `drift_kind` if present (`contract-unchanged` = internal edit only; `contract-changed` = signatures/imports changed) and run `docd check --diff --json` (or `docd_check`) to inspect **only** the minimal diff since `verified_commit`.
   - `DIVERGED_BRANCH` / `UNKNOWN_COMMIT`: verify card prose against current code and `docd stamp <card>`.
4. If no cards match (`rg_fallback` returned), run `docd bootstrap` / `docd coverage --json` before creating a new subsystem card.

## 2. Recording & Maintaining Knowledge
- **Cards (`.docd/cards/<id>.md`):** Keep `<=150` lines; focus on *why*, cross-boundary flows, invariants, blast-radius coupling, and exact verify commands. Keep `MAP.md` synced via `docd map --sync`.
- **Decisions (`.docd/decisions.md`):** **NEVER edit or delete existing entries.** Append new constraints via `docd decide --scope "<glob>" --rule "..." --why "..."` (or `--supersedes D-NNN` when replacing a prior rule).

## 3. Before Finishing Any Code Task
1. Run `docd check --diff --json`.
2. Patch any cards dirtied by your changes, append any new architectural decisions via `docd decide`, and run `docd stamp <card>` on verified cards.
3. Confirm `docd check` exits `0` (zero schema, link, or tamper errors).
