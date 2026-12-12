"""Polyglot tree-sitter symbol/import extraction, SQLite cache, and Personalized PageRank."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from tree_sitter_language_pack import get_parser

from docd.security import resolve_within_repo
from docd.store import docd_dir

EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cs": "c_sharp",
    ".swift": "swift",
    ".scala": "scala",
}

DEF_NODE_TYPES = {
    "function_definition",
    "function_declaration",
    "async_function_declaration",
    "generator_function_declaration",
    "method_definition",
    "method_declaration",
    "function_item",
    "class_definition",
    "class_declaration",
    "interface_declaration",
    "type_alias_declaration",
    "type_declaration",
    "struct_item",
    "enum_item",
    "enum_declaration",
    "trait_item",
    "module",
}

IDENT_NODE_TYPES = {
    "identifier",
    "type_identifier",
    "property_identifier",
    "field_identifier",
    "constant",
}

IMPORT_NODE_TYPES = {
    "import_statement",
    "import_from_statement",
    "import_declaration",
    "export_statement",
    "use_declaration",
    "include_directive",
}

STRING_NODE_TYPES = {"string", "string_fragment", "interpreted_string_literal", "string_literal"}

STOP_SYMBOLS = {
    "main",
    "init",
    "test",
    "tests",
    "index",
    "self",
    "this",
    "true",
    "false",
    "none",
    "null",
    "error",
    "value",
    "data",
    "item",
    "items",
    "name",
    "type",
    "args",
    "kwargs",
    "opts",
    "options",
    "config",
    "result",
    "context",
    "ctx",
    "req",
    "res",
    "err",
}

MAX_FILE_BYTES = 512 * 1024


@dataclass(slots=True)
class FileTags:
    """Extracted definitions, referenced identifiers, and import hints for one file."""

    path: str
    defs: list[str]
    refs: list[str]
    imports: list[str]


def detect_language(rel_path: str) -> str | None:
    """Return tree-sitter language name for file extension, or None if unsupported."""
    return EXT_TO_LANG.get(Path(rel_path).suffix.lower())


@lru_cache(maxsize=32)
def _cached_parser(lang: str):
    return get_parser(lang)


def _node_text(node) -> str:
    return node.text.decode("utf-8", errors="ignore") if node.text else ""


def _first_ident(node) -> str | None:
    named = node.child_by_field_name("name")
    if named is not None:
        txt = _node_text(named).strip()
        if txt:
            return txt
    for child in node.children:
        if child.type in IDENT_NODE_TYPES:
            txt = _node_text(child).strip()
            if txt:
                return txt
    return None


def extract_file_tags(rel_path: str, source_bytes: bytes) -> FileTags:
    """Parse source_bytes with tree-sitter and extract defs, refs, and import hints."""
    lang = detect_language(rel_path)
    if not lang or len(source_bytes) > MAX_FILE_BYTES:
        return FileTags(path=rel_path, defs=[], refs=[], imports=[])

    parser = _cached_parser(lang)
    tree = parser.parse(source_bytes)

    defs: list[str] = []
    def_set: set[str] = set()
    refs_set: set[str] = set()
    imports_set: set[str] = set()

    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        ntype = node.type

        if ntype in DEF_NODE_TYPES:
            name = _first_ident(node)
            if name and len(name) >= 3 and name.lower() not in STOP_SYMBOLS and name not in def_set:
                def_set.add(name)
                defs.append(name)
        elif ntype == "lexical_declaration" or ntype == "variable_declaration":
            # Capture top-level exported/module `export const foo = ...` patterns
            if node.parent and node.parent.type in {"program", "export_statement", "module"}:
                for child in node.children:
                    if child.type == "variable_declarator":
                        name = _first_ident(child)
                        if name and len(name) >= 3 and name.lower() not in STOP_SYMBOLS and name not in def_set:
                            def_set.add(name)
                            defs.append(name)
        elif ntype in IMPORT_NODE_TYPES:
            _collect_import_strings(node, imports_set)
        elif ntype in IDENT_NODE_TYPES:
            txt = _node_text(node).strip()
            if len(txt) >= 3 and txt.lower() not in STOP_SYMBOLS:
                refs_set.add(txt)

        # Push children in reverse so traversal stays left-to-right
        children = node.children
        for idx in range(len(children) - 1, -1, -1):
            stack.append(children[idx])

    refs = sorted(refs_set - def_set)
    return FileTags(path=rel_path, defs=defs, refs=refs, imports=sorted(imports_set))


def _collect_import_strings(import_node, out: set[str]) -> None:
    stack = [import_node]
    while stack:
        n = stack.pop()
        if n.type in STRING_NODE_TYPES:
            raw = _node_text(n).strip().strip("\"'`")
            if raw and len(raw) >= 2:
                out.add(raw)
        elif n.type in {"dotted_name", "scoped_identifier"}:
            raw = _node_text(n).strip()
            if raw:
                out.add(raw)
        for ch in n.children:
            stack.append(ch)


def _ast_db_path(repo: Path) -> Path:
    cache = docd_dir(repo) / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache / "ast_tags.db"


def _connect_ast_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS file_tags (
            path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            defs_json TEXT NOT NULL,
            refs_json TEXT NOT NULL,
            imports_json TEXT NOT NULL
        )
        """
    )
    return conn


def load_or_extract_tags(repo: Path, rel_paths: list[str]) -> dict[str, FileTags]:
    """Incrementally extract FileTags using mtime/size SQLite cache."""
    conn = _connect_ast_db(_ast_db_path(repo))
    cached: dict[str, tuple[int, int, str, str, str]] = {}
    for row in conn.execute("SELECT path, mtime_ns, size, defs_json, refs_json, imports_json FROM file_tags"):
        cached[row["path"]] = (
            row["mtime_ns"],
            row["size"],
            row["defs_json"],
            row["refs_json"],
            row["imports_json"],
        )

    results: dict[str, FileTags] = {}
    updates: list[tuple[str, int, int, str, str, str]] = []

    for rel in rel_paths:
        try:
            full = resolve_within_repo(repo, repo / rel)
        except ValueError:
            continue
        if not full.is_file():
            continue
        try:
            st = full.stat()
        except OSError:
            continue
        hit = cached.get(rel)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            results[rel] = FileTags(
                path=rel,
                defs=json.loads(hit[2]),
                refs=json.loads(hit[3]),
                imports=json.loads(hit[4]),
            )
            continue

        try:
            raw = full.read_bytes()
        except OSError:
            continue
        tags = extract_file_tags(rel, raw)
        results[rel] = tags
        updates.append(
            (
                rel,
                st.st_mtime_ns,
                st.st_size,
                json.dumps(tags.defs),
                json.dumps(tags.refs),
                json.dumps(tags.imports),
            )
        )

    if updates:
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO file_tags (path, mtime_ns, size, defs_json, refs_json, imports_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                updates,
            )
    conn.close()
    return results


def _resolve_import_target(importer: str, spec: str, known_set: set[str], stem_index: dict[str, list[str]]) -> list[str]:
    """Best-effort polyglot import resolution against known tracked paths."""
    if spec.startswith("."):
        base = (Path(importer).parent / spec).as_posix()
        # Normalize .. segments via Posix path logic
        norm_parts: list[str] = []
        for part in base.split("/"):
            if part in {"", "."}:
                continue
            if part == "..":
                if norm_parts:
                    norm_parts.pop()
            else:
                norm_parts.append(part)
        prefix = "/".join(norm_parts)
        matches: list[str] = []
        if prefix in known_set:
            matches.append(prefix)
        for ext in EXT_TO_LANG:
            cand = f"{prefix}{ext}"
            if cand in known_set:
                matches.append(cand)
            idx_cand = f"{prefix}/index{ext}"
            if idx_cand in known_set:
                matches.append(idx_cand)
        return matches

    # Dotted module (Python/Java) or package subpath
    tail = spec.replace(".", "/").rsplit("/", 1)[-1]
    return stem_index.get(tail, [])[:3]


def build_reference_graph(
    tags_by_file: dict[str, FileTags],
    all_known_files: list[str],
    cochange_edges: dict[tuple[str, str], int] | None = None,
) -> dict[str, dict[str, float]]:
    """Build weighted directed file graph from AST symbol refs, imports, and git co-change."""
    def_owners: dict[str, list[str]] = defaultdict(list)
    for fpath, tags in tags_by_file.items():
        for sym in tags.defs:
            def_owners[sym].append(fpath)

    known_set = set(all_known_files)
    stem_index: dict[str, list[str]] = defaultdict(list)
    for p in all_known_files:
        stem = Path(p).stem
        if len(stem) >= 3 and stem not in {"index", "main", "init", "__init__", "mod", "utils", "types"}:
            stem_index[stem].append(p)

    adj: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    for src, tags in tags_by_file.items():
        # Symbol reference edges (damp overly common symbols defined in >12 files)
        for sym in tags.refs:
            owners = def_owners.get(sym)
            if not owners or len(owners) > 12:
                continue
            w = 1.0 / len(owners)
            for dst in owners:
                if dst != src:
                    adj[src][dst] += w

        # Import edges carry strong architectural signal
        for imp in tags.imports:
            for dst in _resolve_import_target(src, imp, known_set, stem_index):
                if dst != src:
                    adj[src][dst] += 2.0

    if cochange_edges:
        for (a, b), cnt in cochange_edges.items():
            if a in tags_by_file and b in tags_by_file:
                w = min(3.0, 0.5 * cnt)
                adj[a][b] += w
                adj[b][a] += w

    return adj


def personalized_pagerank(
    nodes: list[str],
    adj: dict[str, dict[str, float]],
    personalization: dict[str, float],
    damping: float = 0.85,
    iterations: int = 20,
) -> dict[str, float]:
    """Compute Personalized PageRank over sparse directed weighted graph."""
    if not nodes:
        return {}
    node_set = set(nodes)
    total_p = sum(max(0.0, personalization.get(n, 0.0)) for n in nodes)
    if total_p <= 0:
        seed = {n: 1.0 / len(nodes) for n in nodes}
    else:
        seed = {n: max(0.0, personalization.get(n, 0.0)) / total_p for n in nodes}

    ranks = dict(seed)
    out_totals = {
        u: sum(w for v, w in nbrs.items() if v in node_set)
        for u, nbrs in adj.items()
        if u in node_set
    }

    for _ in range(iterations):
        next_ranks = {n: (1.0 - damping) * seed[n] for n in nodes}
        dangling_mass = 0.0
        for u in nodes:
            tot = out_totals.get(u, 0.0)
            ru = ranks[u]
            if tot <= 0.0:
                dangling_mass += ru
                continue
            scale = damping * ru / tot
            for v, w in adj[u].items():
                if v in node_set:
                    next_ranks[v] += scale * w
        if dangling_mass > 0.0:
            dangling_share = damping * dangling_mass
            for n in nodes:
                next_ranks[n] += dangling_share * seed[n]
        ranks = next_ranks
    return ranks


def compute_signature_hash(repo: Path, rel_paths: list[str], max_files: int = 200) -> str | None:
    """Compute SHA-256[:16] over normalized AST definitions and imports for rel_paths."""
    ast_paths = sorted(p for p in rel_paths if detect_language(p))
    if not ast_paths or len(ast_paths) > max_files:
        return None
    tags_map = load_or_extract_tags(repo, ast_paths)
    h = hashlib.sha256()
    for p in ast_paths:
        t = tags_map.get(p)
        if t is None:
            continue
        payload = json.dumps({"p": p, "d": t.defs, "i": t.imports}, separators=(",", ":"))
        h.update(payload.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()[:16]
