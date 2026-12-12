"""Day-0 deterministic polyglot bootstrap: topology, co-change hotspots, PageRank, and candidate cards."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from docd.ast_graph import (
    build_reference_graph,
    detect_language,
    load_or_extract_tags,
    personalized_pagerank,
)
from docd.coverage import WatchMatcher, bucket_dir, is_ignored_source
from docd.git_ops import recent_commits_files, tracked_files
from docd.store import docd_dir, init_store, load_all_cards

MANIFEST_FILES = {
    "package.json",
    "pyproject.toml",
    "setup.py",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "Gemfile",
    "composer.json",
    "deno.json",
    "jsr.json",
    "tsconfig.json",
}

ENTRYPOINT_STEMS = {"index", "main", "app", "cli", "server", "mod", "__init__", "lib", "router"}


def _is_test_path(rel_path: str) -> bool:
    low = rel_path.lower()
    name = Path(low).name
    return (
        ".test." in name
        or ".spec." in name
        or name.startswith("test_")
        or name.endswith("_test.go")
        or "/tests/" in f"/{low}"
        or "/__tests__/" in f"/{low}"
    )


def _is_entrypoint(rel_path: str) -> bool:
    return Path(rel_path).stem.lower() in ENTRYPOINT_STEMS


def _slugify(bucket: str) -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", bucket.lower()).strip("-")
    return raw[:50] or "root-core"


def _select_files_for_ast(
    buckets: dict[str, list[str]],
    churn: dict[str, int],
    parse_budget: int,
) -> list[str]:
    """Select all supported files under budget, or balanced hot/entrypoint samples on 100k+ repos."""
    supported_by_bucket: dict[str, list[str]] = {}
    total_supported = 0
    for b, flist in buckets.items():
        supp = [f for f in flist if detect_language(f)]
        if supp:
            supported_by_bucket[b] = supp
            total_supported += len(supp)

    if total_supported <= parse_budget:
        return [f for flist in supported_by_bucket.values() for f in flist]

    # Rank buckets by churn + file count, then pick round-robin prioritized files per bucket
    ranked_buckets = sorted(
        supported_by_bucket.keys(),
        key=lambda b: (sum(churn.get(f, 0) for f in supported_by_bucket[b]), len(supported_by_bucket[b])),
        reverse=True,
    )
    selected: list[str] = []
    seen: set[str] = set()
    per_bucket_cap = max(5, parse_budget // max(1, min(len(ranked_buckets), 60)))

    for b in ranked_buckets:
        if len(selected) >= parse_budget:
            break
        ordered = sorted(
            supported_by_bucket[b],
            key=lambda f: (
                0 if _is_test_path(f) else 1,
                churn.get(f, 0),
                1 if _is_entrypoint(f) else 0,
            ),
            reverse=True,
        )
        for f in ordered[:per_bucket_cap]:
            if f not in seen:
                seen.add(f)
                selected.append(f)
                if len(selected) >= parse_budget:
                    break
    return selected


def _write_bootstrap_map(
    repo: Path,
    total_files: int,
    manifests: list[str],
    languages: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    force_update: bool,
) -> bool:
    """Populate concise overview in .docd/MAP.md if blank/template or force_update=True."""
    map_path = docd_dir(repo) / "MAP.md"
    existing = map_path.read_text(encoding="utf-8") if map_path.exists() else ""
    cards_marker = "## Cards"
    cards_tail = ""
    if cards_marker in existing:
        cards_tail = existing.split(cards_marker, 1)[1].strip()

    has_custom_overview = "## Topology" in existing
    if has_custom_overview and not force_update:
        return False

    lang_str = ", ".join(f"{l['language']} ({l['files']})" for l in languages[:6]) or "unknown"
    manifest_str = ", ".join(f"`{m}`" for m in manifests[:8]) or "none detected"
    top_lines = [
        f"- `{c['directory']}` — {c['file_count']} files, churn={c['recent_churn']}, "
        f"central=`{c['central_files'][0]}`" if c["central_files"] else f"- `{c['directory']}` — {c['file_count']} files"
        for c in candidates[:10]
    ]
    tail_block = cards_tail if cards_tail else "<!-- Add one bullet per domain/flow card -->"

    content = (
        "# System Map\n\n"
        "> Concise repo router (`<=80` lines). Keep derived symbol lists out; link `.docd/cards/*.md` below.\n\n"
        "## Topology (auto-bootstrapped)\n\n"
        f"- **Tracked source files:** {total_files}\n"
        f"- **Languages:** {lang_str}\n"
        f"- **Manifests:** {manifest_str}\n\n"
        "### Top Subsystems (by PageRank + churn)\n\n"
        + ("\n".join(top_lines) if top_lines else "- (none)")
        + f"\n\n{cards_marker}\n\n{tail_block}\n"
    )
    map_path.write_text(content, encoding="utf-8")
    return True


def run_bootstrap(
    repo: Path,
    commit_window: int = 500,
    depth: int = 2,
    top_n: int = 12,
    parse_budget: int = 1500,
    update_map: bool = False,
) -> dict[str, Any]:
    """Run Day-0 polyglot structural scan and emit ranked subsystem card candidates."""
    init_store(repo)
    all_files = [f for f in tracked_files(repo) if not is_ignored_source(f)]
    manifests = [f for f in all_files if Path(f).name in MANIFEST_FILES]

    lang_counts: Counter[str] = Counter()
    buckets: dict[str, list[str]] = defaultdict(list)
    for f in all_files:
        lang = detect_language(f)
        if lang:
            lang_counts[lang] += 1
        buckets[bucket_dir(f, depth=depth)].append(f)

    # Bounded git log churn + co-change mining
    commits = recent_commits_files(repo, limit=commit_window)
    churn: dict[str, int] = defaultdict(int)
    file_cochange: dict[tuple[str, str], int] = defaultdict(int)
    bucket_cochange: dict[str, Counter[str]] = defaultdict(Counter)

    for cfiles in commits:
        filtered = [f for f in cfiles if not is_ignored_source(f)]
        for f in filtered:
            churn[f] += 1
        if 2 <= len(filtered) <= 25:
            touched_buckets = sorted({bucket_dir(f, depth=depth) for f in filtered})
            for i in range(len(touched_buckets)):
                for j in range(i + 1, len(touched_buckets)):
                    b1, b2 = touched_buckets[i], touched_buckets[j]
                    bucket_cochange[b1][b2] += 1
                    bucket_cochange[b2][b1] += 1
            for i in range(len(filtered)):
                for j in range(i + 1, len(filtered)):
                    a, b = sorted((filtered[i], filtered[j]))
                    file_cochange[(a, b)] += 1

    ast_targets = _select_files_for_ast(buckets, churn, parse_budget=parse_budget)
    tags_by_file = load_or_extract_tags(repo, ast_targets)
    adj = build_reference_graph(tags_by_file, all_files, cochange_edges=file_cochange)

    # Bias Personalized PageRank toward high-churn non-test files and entrypoints
    personalization = {
        f: (0.25 if _is_test_path(f) else 1.0)
        * (1.0 + 3.0 * churn.get(f, 0))
        * (1.5 if _is_entrypoint(f) else 1.0)
        for f in ast_targets
    }
    ranks = personalized_pagerank(ast_targets, adj, personalization)

    # Also track AST cross-bucket coupling
    ast_bucket_coupling: dict[str, Counter[str]] = defaultdict(Counter)
    for src, nbrs in adj.items():
        b_src = bucket_dir(src, depth=depth)
        for dst, w in nbrs.items():
            b_dst = bucket_dir(dst, depth=depth)
            if b_dst != b_src:
                ast_bucket_coupling[b_src][b_dst] += int(round(max(1.0, w)))

    cards, _ = load_all_cards(repo)
    matcher = WatchMatcher([pat for c in cards for pat in c.watch])

    bucket_rows: list[dict[str, Any]] = []
    max_pr = 0.0
    max_churn = 0
    max_coupling = 0

    raw_stats: list[tuple[str, float, int, int]] = []
    for b, flist in buckets.items():
        if b == "." and len(flist) <= 5:
            continue
        pr_sum = sum(ranks.get(f, 0.0) for f in flist)
        ch_sum = sum(churn.get(f, 0) for f in flist)
        coup_sum = sum(bucket_cochange[b].values()) + sum(ast_bucket_coupling[b].values())
        max_pr = max(max_pr, pr_sum)
        max_churn = max(max_churn, ch_sum)
        max_coupling = max(max_coupling, coup_sum)
        raw_stats.append((b, pr_sum, ch_sum, coup_sum))

    for b, pr_sum, ch_sum, coup_sum in raw_stats:
        flist = buckets[b]
        norm_pr = (pr_sum / max_pr) if max_pr > 0 else 0.0
        norm_ch = (ch_sum / max_churn) if max_churn > 0 else 0.0
        norm_co = (coup_sum / max_coupling) if max_coupling > 0 else 0.0
        composite = round(0.50 * norm_pr + 0.35 * norm_ch + 0.15 * norm_co, 4)

        central = sorted(
            [f for f in flist if not _is_test_path(f)] or flist,
            key=lambda f: (ranks.get(f, 0.0), churn.get(f, 0), 1 if _is_entrypoint(f) else 0),
            reverse=True,
        )[:5]

        symbols: list[str] = []
        for cf in central:
            t = tags_by_file.get(cf)
            if t:
                for sym in t.defs:
                    if sym not in symbols:
                        symbols.append(sym)
                        if len(symbols) >= 12:
                            break
            if len(symbols) >= 12:
                break

        combined_coupling = bucket_cochange[b] + ast_bucket_coupling[b]
        coupled_with = [k for k, _ in combined_coupling.most_common(4)]
        covered_count = sum(1 for f in flist if matcher.matches(f))
        watch_glob = "*" if b == "." else f"{b}/**"
        suggested_kind = "boundary" if any(k in b.lower() for k in ("adapter", "client", "middleware", "api")) else "flow"

        bucket_rows.append(
            {
                "directory": b,
                "score": composite,
                "pagerank": round(pr_sum, 5),
                "recent_churn": ch_sum,
                "file_count": len(flist),
                "covered": covered_count == len(flist),
                "central_files": central,
                "top_symbols": symbols,
                "coupled_with": coupled_with,
                "suggested_card": {
                    "id": _slugify(b),
                    "kind": suggested_kind,
                    "watch": [watch_glob],
                },
            }
        )

    bucket_rows.sort(key=lambda r: (r["score"], r["recent_churn"], r["file_count"]), reverse=True)
    candidates = [r for r in bucket_rows if not r["covered"]][:top_n]
    languages = [{"language": lang, "files": cnt} for lang, cnt in lang_counts.most_common()]

    map_updated = _write_bootstrap_map(
        repo=repo,
        total_files=len(all_files),
        manifests=sorted(manifests),
        languages=languages,
        candidates=bucket_rows[:top_n],
        force_update=update_map,
    )

    cache_file = docd_dir(repo) / ".cache" / "bootstrap-candidates.json"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "total_source_files": len(all_files),
        "ast_parsed_files": len(tags_by_file),
        "commits_scanned": len(commits),
        "languages": languages,
        "manifests": sorted(manifests),
        "map_updated": map_updated,
        "candidates": candidates,
    }
    cache_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
