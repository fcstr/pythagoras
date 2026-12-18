"""Experimental Semantic Context Framework — AST/structural workspace indexing,
SQLite vector storage, ID-driven vector-space reasoning (map, search, near,
bridge, steer, graph), progressive zoom (signature/skeleton/full), and
semantic conversation compaction.

Designed with Python stdlib only (no numpy/faiss dependency):
- Supports any OpenAI-compatible `/v1/embeddings` server (llama.cpp, Ollama,
  OpenAI, LiteLLM) configured in Settings → Semantic.
- Ships with a fast, deterministic local identifier-aware hashed semantic
  vectorizer (word stems + camel/snake splitting + char 3/4-grams + path/kind
  features) so vector geometry works immediately offline as well.
"""

from __future__ import annotations

from array import array
import ast
from collections import Counter, defaultdict
import hashlib
import json
import math
import operator
import os
import re
import struct
import threading
import time
from typing import Any, Optional
import urllib.error
import urllib.request

from .db import _db_lock, _row, _rows, get_db, get_setting, put_setting

SEMANTIC_CONFIG_KEY = "semantic_config"

DEFAULT_LOCAL_DIM = 256
MAX_INDEXABLE_BYTES = 256 * 1024  # skip huge generated/minified blobs
MAX_FILES_PER_WORKSPACE = 2000

_SKIP_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "dist",
    "build",
    "out",
    "target",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    ".tox",
    ".next",
    ".nuxt",
    ".vite",
    ".cache",
    "coverage",
    ".idea",
    ".vscode",
    "generated",
})

_SKIP_FILES = frozenset({
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "bun.lock",
    "bun.lockb",
    "Cargo.lock",
    "poetry.lock",
    "uv.lock",
    "auth.json",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
})

_SKIP_SENSITIVE_EXTS = frozenset({
    ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".crt", ".der", ".env",
})

_TEXT_EXTS = frozenset({
    ".py", ".pyi",
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".md", ".mdx", ".rst", ".txt",
    ".json", ".toml", ".yaml", ".yml", ".ini", ".cfg",
    ".sh", ".bash", ".zsh",
    ".sql", ".css", ".scss", ".html", ".xml", ".svg",
    ".go", ".rs", ".java", ".kt", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".rb", ".php", ".swift",
})

_STOPWORDS = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "not", "but", "have", "has", "had", "can", "will", "into", "out", "use",
    "def", "return", "none", "true", "false", "self", "cls", "import", "pass",
    "const", "let", "var", "function", "export", "default", "async", "await",
    "if", "else", "elif", "try", "except", "finally", "while", "break", "continue",
    "class", "type", "interface", "void", "string", "number", "boolean", "any",
})

_index_lock = threading.Lock()


class SemanticError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# Configuration (SQLite settings table, API key redacted on read)
# ---------------------------------------------------------------------------

def _default_config() -> dict[str, Any]:
    return {
        "embedBaseUrl": "",
        "embedApiKey": "",
        "embedModel": "",
        "timeoutSeconds": 30,
        "localDim": DEFAULT_LOCAL_DIM,
        "semanticCompactionAllModes": False,
        "autoIndexOnQuery": True,
    }


def load_semantic_config_raw() -> dict[str, Any]:
    cfg = _default_config()
    raw = get_setting(SEMANTIC_CONFIG_KEY)
    if raw:
        try:
            saved = json.loads(raw)
            if isinstance(saved, dict):
                cfg.update(saved)
        except ValueError:
            pass
    return cfg


def get_semantic_config() -> dict[str, Any]:
    raw = load_semantic_config_raw()
    has_remote = bool((raw.get("embedBaseUrl") or "").strip())
    return {
        "embedBaseUrl": str(raw.get("embedBaseUrl") or ""),
        "hasEmbedApiKey": bool((raw.get("embedApiKey") or "").strip()),
        "embedModel": str(raw.get("embedModel") or ""),
        "timeoutSeconds": int(raw.get("timeoutSeconds") or 30),
        "localDim": int(raw.get("localDim") or DEFAULT_LOCAL_DIM),
        "semanticCompactionAllModes": bool(raw.get("semanticCompactionAllModes")),
        "autoIndexOnQuery": bool(raw.get("autoIndexOnQuery", True)),
        "activeProvider": (
            f"remote:{raw.get('embedModel') or 'default'}"
            if has_remote
            else f"local-{int(raw.get('localDim') or DEFAULT_LOCAL_DIM)}d"
        ),
    }


def save_semantic_config(patch: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise SemanticError("Config payload must be an object", 400)
    cur = load_semantic_config_raw()
    if "embedBaseUrl" in patch:
        url = str(patch["embedBaseUrl"] or "").strip().rstrip("/")
        if url and not (url.startswith("http://") or url.startswith("https://")):
            raise SemanticError("embedBaseUrl must start with http:// or https://", 400)
        cur["embedBaseUrl"] = url
    if "embedApiKey" in patch:
        v = patch["embedApiKey"]
        cur["embedApiKey"] = "" if v is None else str(v).strip()
    if "embedModel" in patch:
        cur["embedModel"] = str(patch["embedModel"] or "").strip()
    if "timeoutSeconds" in patch:
        try:
            t = int(patch["timeoutSeconds"])
        except (TypeError, ValueError) as e:
            raise SemanticError("timeoutSeconds must be an integer", 400) from e
        cur["timeoutSeconds"] = max(5, min(300, t))
    if "localDim" in patch:
        try:
            d = int(patch["localDim"])
        except (TypeError, ValueError) as e:
            raise SemanticError("localDim must be an integer", 400) from e
        cur["localDim"] = max(64, min(1024, d))
    if "semanticCompactionAllModes" in patch:
        cur["semanticCompactionAllModes"] = bool(patch["semanticCompactionAllModes"])
    if "autoIndexOnQuery" in patch:
        cur["autoIndexOnQuery"] = bool(patch["autoIndexOnQuery"])
    put_setting(SEMANTIC_CONFIG_KEY, json.dumps(cur))
    return get_semantic_config()


# ---------------------------------------------------------------------------
# Vector math & tokenization (pure stdlib, fast float32 blobs)
# ---------------------------------------------------------------------------

def _split_identifiers(text: str) -> list[str]:
    """Split text & code identifiers (camelCase, snake_case, kebab-case, paths)
    into lowercase semantic tokens."""
    if not text:
        return []
    # Insert space at camelCase boundaries
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    expanded = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", expanded)
    raw = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[0-9]+", expanded)
    out: list[str] = []
    for tok in raw:
        parts = [p.lower() for p in tok.split("_") if p]
        for p in parts:
            if len(p) >= 2:
                out.append(p)
        if len(parts) > 1:
            joined = "".join(parts)
            if len(joined) >= 4:
                out.append(joined)
    return out


def _local_embed(text: str, *, dim: int = DEFAULT_LOCAL_DIM) -> list[float]:
    """Deterministic identifier-aware semantic feature hashing into an
    L2-normalized float vector. Captures whole tokens, token bigrams, and
    character 3/4-grams so morphological & naming variants sit close together."""
    vec = [0.0] * dim
    tokens = _split_identifiers(text)
    if not tokens:
        return vec

    counts = Counter(tokens)

    def _add(feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8", "ignore"), digest_size=8).digest()
        h1, h2 = struct.unpack("<II", digest)
        idx = h1 % dim
        sign = 1.0 if (h2 & 1) == 0 else -1.0
        vec[idx] += sign * weight

    for tok, cnt in counts.items():
        if tok in _STOPWORDS:
            continue
        tf = 1.0 + math.log(cnt)
        # Whole token feature (strongest weight)
        _add(f"w:{tok}", 2.2 * tf)
        # Subword prefix/suffix stem (helps authenticate <-> auth <-> authentication)
        if len(tok) >= 5:
            _add(f"p:{tok[:4]}", 0.9 * tf)
        # Character 3-grams for morphological/fuzzy proximity
        padded = f"<{tok}>"
        if len(tok) >= 3:
            for i in range(len(padded) - 2):
                _add(f"g:{padded[i:i+3]}", 0.35 * tf)

    # Ordered token bigrams (captures phrases like "vector space", "rate limit")
    meaningful = [t for t in tokens if t not in _STOPWORDS][:200]
    for i in range(len(meaningful) - 1):
        _add(f"b:{meaningful[i]}_{meaningful[i+1]}", 1.1)

    return _l2_normalize(vec)


def _l2_normalize(vec: list[float]) -> list[float]:
    norm_sq = sum(x * x for x in vec)
    if norm_sq <= 1e-12:
        return vec
    inv = 1.0 / math.sqrt(norm_sq)
    return [x * inv for x in vec]


def _pack_vec(vec: list[float]) -> bytes:
    arr = array("f", vec)
    return arr.tobytes()


def _unpack_vec(blob: bytes) -> array:
    arr = array("f")
    arr.frombytes(blob)
    return arr


def _dot(a: Any, b: Any) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    return float(sum(map(operator.mul, a, b)))


def _resolve_embed_endpoint(base: str) -> str:
    b = base.strip().rstrip("/")
    if b.endswith("/embeddings"):
        return b
    if b.endswith("/v1"):
        return f"{b}/embeddings"
    return f"{b}/v1/embeddings"


def _call_remote_embeddings_checked(
    texts: list[str],
    cfg: dict[str, Any],
) -> tuple[Optional[list[list[float]]], Optional[str]]:
    base = (cfg.get("embedBaseUrl") or "").strip().rstrip("/")
    if not base or not texts:
        return None, "No remote embeddings URL configured"
    endpoint = _resolve_embed_endpoint(base)
    model = (cfg.get("embedModel") or "").strip() or "text-embedding-3-small"
    headers = {"Content-Type": "application/json"}
    key = (cfg.get("embedApiKey") or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    timeout = int(cfg.get("timeoutSeconds") or 30)

    out: list[list[float]] = []
    batch_size = 32
    for i in range(0, len(texts), batch_size):
        batch = [t[:6000] for t in texts[i : i + batch_size]]
        payload = json.dumps({"model": model, "input": batch}).encode("utf-8")
        req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:240]
            except Exception:
                pass
            return None, f"HTTP {e.code} {e.reason}" + (f": {detail}" if detail else "")
        except Exception as e:
            return None, f"{type(e).__name__}: {e}"
        items = body.get("data")
        if not isinstance(items, list) or len(items) != len(batch):
            return None, "Unexpected /v1/embeddings response shape (missing data array)"
        items_sorted = sorted(items, key=lambda x: int(x.get("index", 0)))
        for item in items_sorted:
            emb = item.get("embedding")
            if not isinstance(emb, list) or not emb:
                return None, "Embedding item missing numeric vector"
            out.append(_l2_normalize([float(x) for x in emb]))
    return out, None


def _call_remote_embeddings(texts: list[str], cfg: dict[str, Any]) -> Optional[list[list[float]]]:
    vecs, _err = _call_remote_embeddings_checked(texts, cfg)
    return vecs


def test_embed_connection(override: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Probe the configured (or candidate unsaved) embedding backend and return
    exact dimensions, latency, and actionable errors without mutating settings."""
    cfg = load_semantic_config_raw()
    if isinstance(override, dict):
        if "embedBaseUrl" in override:
            url = str(override["embedBaseUrl"] or "").strip().rstrip("/")
            if url and not (url.startswith("http://") or url.startswith("https://")):
                raise SemanticError("embedBaseUrl must start with http:// or https://", 400)
            cfg["embedBaseUrl"] = url
        if "embedModel" in override:
            cfg["embedModel"] = str(override["embedModel"] or "").strip()
        if "embedApiKey" in override:
            v = override["embedApiKey"]
            if v is None:
                cfg["embedApiKey"] = ""
            elif str(v).strip():
                cfg["embedApiKey"] = str(v).strip()
        if "timeoutSeconds" in override and override["timeoutSeconds"] is not None:
            try:
                cfg["timeoutSeconds"] = max(3, min(120, int(override["timeoutSeconds"])))
            except (TypeError, ValueError):
                pass
        if "localDim" in override and override["localDim"] is not None:
            try:
                cfg["localDim"] = max(64, min(1024, int(override["localDim"])))
            except (TypeError, ValueError):
                pass

    t0 = time.monotonic()
    base = (cfg.get("embedBaseUrl") or "").strip()
    if not base:
        dim = int(cfg.get("localDim") or DEFAULT_LOCAL_DIM)
        vec = _local_embed("semantic vector space connectivity probe", dim=dim)
        ms = round((time.monotonic() - t0) * 1000.0, 1)
        return {
            "ok": True,
            "mode": "local",
            "provider": f"local-{dim}d",
            "dim": len(vec),
            "latencyMs": ms,
            "message": f"Built-in deterministic local vectorizer active ({len(vec)}d).",
        }

    endpoint = _resolve_embed_endpoint(base)
    model = (cfg.get("embedModel") or "").strip() or "text-embedding-3-small"
    vecs, err = _call_remote_embeddings_checked(["semantic vector space connectivity probe"], cfg)
    ms = round((time.monotonic() - t0) * 1000.0, 1)
    if vecs is None:
        return {
            "ok": False,
            "mode": "remote",
            "endpoint": endpoint,
            "model": model,
            "provider": f"remote:{model}",
            "dim": 0,
            "latencyMs": ms,
            "error": err or "Failed to connect to embeddings endpoint",
        }
    return {
        "ok": True,
        "mode": "remote",
        "endpoint": endpoint,
        "model": model,
        "provider": f"remote:{model}",
        "dim": len(vecs[0]),
        "latencyMs": ms,
        "message": f"Connected to {endpoint} ({model}, {len(vecs[0])}d in {ms} ms).",
    }


def embed_texts(texts: list[str], cfg: Optional[dict[str, Any]] = None) -> tuple[str, list[list[float]]]:
    """Embed a batch of texts using the configured remote `/v1/embeddings`
    endpoint when reachable, falling back seamlessly to the local vectorizer."""
    c = cfg or load_semantic_config_raw()
    if (c.get("embedBaseUrl") or "").strip():
        remote = _call_remote_embeddings(texts, c)
        if remote is not None:
            provider = f"remote:{(c.get('embedModel') or 'default').strip()}"
            return provider, remote
    dim = int(c.get("localDim") or DEFAULT_LOCAL_DIM)
    return f"local-{dim}d", [_local_embed(t, dim=dim) for t in texts]


# ---------------------------------------------------------------------------
# Structural AST / Markdown / TS-JS Code Parsers (exact line spans + edges)
# ---------------------------------------------------------------------------

def _node_id(workspace: str, file_path: str, kind: str, name: str, occurrence: int = 0) -> str:
    """Line-number-independent deterministic Node ID so edits shifting line
    numbers never invalidate Semantic Working Sets, compaction anchors, or
    cross-file graph edges."""
    suffix = f"#{occurrence}" if occurrence > 0 else ""
    raw = f"{workspace}|{file_path}|{kind}|{name}{suffix}".encode("utf-8")
    return "n-" + hashlib.sha256(raw).hexdigest()[:10]


def _make_id_allocator(workspace: str, rel_path: str):
    seen: Counter[tuple[str, str]] = Counter()

    def alloc(kind: str, name: str) -> str:
        occ = seen[(kind, name)]
        seen[(kind, name)] += 1
        return _node_id(workspace, rel_path, kind, name, occ)

    return alloc


def _est_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def _slice_lines(lines: list[str], start_line: int, end_line: int) -> str:
    s = max(1, start_line) - 1
    e = min(len(lines), max(start_line, end_line))
    return "\n".join(lines[s:e])


def _py_signature(node: ast.AST) -> str:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        prefix = "async def " if isinstance(node, ast.AsyncFunctionDef) else "def "
        try:
            args = ast.unparse(node.args)
        except Exception:
            args = "..."
        ret = ""
        if node.returns is not None:
            try:
                ret = f" -> {ast.unparse(node.returns)}"
            except Exception:
                pass
        return f"{prefix}{node.name}({args}){ret}"
    if isinstance(node, ast.ClassDef):
        bases = []
        for b in node.bases:
            try:
                bases.append(ast.unparse(b))
            except Exception:
                pass
        base_str = f"({', '.join(bases)})" if bases else ""
        return f"class {node.name}{base_str}"
    return ""


def _py_calls(node: ast.AST) -> set[str]:
    calls: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            fn = sub.func
            if isinstance(fn, ast.Name):
                calls.add(fn.id)
            elif isinstance(fn, ast.Attribute):
                calls.add(fn.attr)
    return calls


def _py_decorators(node: ast.AST) -> list[str]:
    decs = getattr(node, "decorator_list", None) or []
    out: list[str] = []
    for d in decs:
        try:
            out.append("@" + ast.unparse(d))
        except Exception:
            pass
    return out


def _py_start_line(node: ast.AST) -> int:
    ln = int(getattr(node, "lineno", 1) or 1)
    for d in getattr(node, "decorator_list", None) or []:
        dln = getattr(d, "lineno", None)
        if isinstance(dln, int) and dln < ln:
            ln = dln
    return ln


def _parse_python(workspace: str, rel_path: str, text: str) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    """Parse Python via stdlib `ast` into module/class/function/method nodes +
    nested decorated handlers + raw structural edge hints."""
    lines = text.splitlines()
    n_lines = max(1, len(lines))
    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError:
        return _parse_generic_file(workspace, rel_path, text)

    alloc = _make_id_allocator(workspace, rel_path)
    nodes: list[dict[str, Any]] = []
    edge_hints: list[tuple[str, str, str]] = []

    mod_doc = (ast.get_docstring(tree) or "").strip()
    mod_name = os.path.splitext(rel_path)[0].replace("/", ".")
    mod_id = alloc("module", mod_name)

    imports: list[str] = []
    top_sigs: list[str] = []

    def _add_nested_decorated(parent_id: str, parent_name: str, body_stmts: list[ast.stmt]) -> None:
        for child in body_stmts:
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and getattr(child, "decorator_list", None):
                decs = _py_decorators(child)
                dec_prefix = " ".join(decs[:2])
                csig = _py_signature(child)
                full_sig = f"{dec_prefix} {csig}".strip() if dec_prefix else csig
                cs = _py_start_line(child)
                ce = int(getattr(child, "end_lineno", cs) or cs)
                cdoc = (ast.get_docstring(child) or "").strip()
                qname = f"{parent_name}.{child.name}"
                cid = alloc("function", qname)
                nodes.append({
                    "id": cid,
                    "kind": "function",
                    "name": qname,
                    "file_path": rel_path,
                    "start_line": cs,
                    "end_line": ce,
                    "signature": full_sig[:240],
                    "skeleton": (full_sig + (f"\n  {cdoc.splitlines()[0]}" if cdoc else "")),
                    "content": _slice_lines(lines, cs, ce),
                    "symbol_key": child.name,
                })
                edge_hints.append((parent_id, cid, "contains"))
                for callee in _py_calls(child):
                    if callee != child.name:
                        edge_hints.append((cid, callee, "calls"))

    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                imports.append(alias.name)
                edge_hints.append((mod_id, alias.name, "imports"))
        elif isinstance(stmt, ast.ImportFrom):
            mod = stmt.module or ""
            for alias in stmt.names:
                full = f"{mod}.{alias.name}" if mod else alias.name
                imports.append(full)
                edge_hints.append((mod_id, mod or alias.name, "imports"))
                edge_hints.append((mod_id, alias.name, "imports"))
        elif isinstance(stmt, ast.ClassDef):
            sig = _py_signature(stmt)
            top_sigs.append(sig)
            s_ln = _py_start_line(stmt)
            e_ln = int(getattr(stmt, "end_lineno", s_ln) or s_ln)
            cls_doc = (ast.get_docstring(stmt) or "").strip()
            cls_id = alloc("class", stmt.name)
            method_sigs: list[str] = []
            for item in stmt.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    msig = _py_signature(item)
                    method_sigs.append("  " + msig)
                    ms = _py_start_line(item)
                    me = int(getattr(item, "end_lineno", ms) or ms)
                    mdoc = (ast.get_docstring(item) or "").strip()
                    mcontent = _slice_lines(lines, ms, me)
                    mname = f"{stmt.name}.{item.name}"
                    mid = alloc("method", mname)
                    nodes.append({
                        "id": mid,
                        "kind": "method",
                        "name": mname,
                        "file_path": rel_path,
                        "start_line": ms,
                        "end_line": me,
                        "signature": msig,
                        "skeleton": (msig + (f"\n  {mdoc.splitlines()[0]}" if mdoc else "")),
                        "content": mcontent,
                        "symbol_key": item.name,
                    })
                    edge_hints.append((cls_id, mid, "contains"))
                    for callee in _py_calls(item):
                        if callee != item.name:
                            edge_hints.append((mid, callee, "calls"))

            cls_skel_parts = [sig]
            if cls_doc:
                cls_skel_parts.append(f'  """{cls_doc.splitlines()[0]}"""')
            cls_skel_parts.extend(method_sigs[:30])
            nodes.append({
                "id": cls_id,
                "kind": "class",
                "name": stmt.name,
                "file_path": rel_path,
                "start_line": s_ln,
                "end_line": e_ln,
                "signature": sig,
                "skeleton": "\n".join(cls_skel_parts),
                "content": _slice_lines(lines, s_ln, e_ln),
                "symbol_key": stmt.name,
            })
            edge_hints.append((mod_id, cls_id, "contains"))
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decs = _py_decorators(stmt)
            sig = _py_signature(stmt)
            full_sig = (f"{' '.join(decs[:2])} {sig}".strip()) if decs else sig
            top_sigs.append(full_sig[:200])
            s_ln = _py_start_line(stmt)
            e_ln = int(getattr(stmt, "end_lineno", s_ln) or s_ln)
            fdoc = (ast.get_docstring(stmt) or "").strip()
            fid = alloc("function", stmt.name)
            nodes.append({
                "id": fid,
                "kind": "function",
                "name": stmt.name,
                "file_path": rel_path,
                "start_line": s_ln,
                "end_line": e_ln,
                "signature": full_sig[:240],
                "skeleton": (full_sig + (f"\n  {fdoc.splitlines()[0]}" if fdoc else "")),
                "content": _slice_lines(lines, s_ln, e_ln),
                "symbol_key": stmt.name,
            })
            edge_hints.append((mod_id, fid, "contains"))
            for callee in _py_calls(stmt):
                if callee != stmt.name:
                    edge_hints.append((fid, callee, "calls"))
            _add_nested_decorated(fid, stmt.name, stmt.body)

    mod_sig = f"module {rel_path}" + (f" — {mod_doc.splitlines()[0]}" if mod_doc else "")
    mod_skel_lines = [mod_sig]
    if imports:
        mod_skel_lines.append("imports: " + ", ".join(sorted(set(imports))[:20]))
    if top_sigs:
        mod_skel_lines.append("symbols:")
        mod_skel_lines.extend("  " + s for s in top_sigs[:40])
    nodes.insert(0, {
        "id": mod_id,
        "kind": "module",
        "name": rel_path,
        "file_path": rel_path,
        "start_line": 1,
        "end_line": n_lines,
        "signature": mod_sig[:240],
        "skeleton": "\n".join(mod_skel_lines),
        "content": text if len(text) <= 24000 else "\n".join(lines[:200]) + "\n# ... (expand with startLine or symbol nodes)",
        "symbol_key": os.path.splitext(os.path.basename(rel_path))[0],
    })
    return nodes, edge_hints


_TS_DECL_RE = re.compile(
    r"^(?P<export>export\s+(?:default\s+)?)?"
    r"(?:(?P<kind>async\s+function|function|class|interface|type|enum)\s+(?P<name>[A-Za-z_$][A-Za-z0-9_$]*)"
    r"|(?:const|let)\s+(?P<cname>[A-Za-z_$][A-Za-z0-9_$]*)\s*(?::[^=]+)?=\s*(?:(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>|(?:memo|forwardRef|createContext)\s*\(|\{))"
)
_TS_IMPORT_RE = re.compile(r"""^\s*import\s+.*?\s+from\s+['"]([^'"]+)['"]""")
_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\s*\(")


def _find_brace_end(lines: list[str], start_idx: int) -> int:
    depth = 0
    seen_open = False
    for i in range(start_idx, min(len(lines), start_idx + 450)):
        line = lines[i]
        in_str: Optional[str] = None
        escaped = False
        j = 0
        ln_len = len(line)
        while j < ln_len:
            ch = line[j]
            if escaped:
                escaped = False
                j += 1
                continue
            if in_str:
                if ch == "\\":
                    escaped = True
                elif ch == in_str:
                    in_str = None
                j += 1
                continue
            if ch == "/" and j + 1 < ln_len and line[j + 1] == "/":
                break
            if ch in ("'", '"', "`"):
                in_str = ch
                j += 1
                continue
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
                if seen_open and depth <= 0:
                    return i + 1
            j += 1
        if not seen_open and line.rstrip().endswith(";"):
            return i + 1
    return min(len(lines), start_idx + 12)


def _parse_ts_js(workspace: str, rel_path: str, text: str) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    lines = text.splitlines()
    n_lines = max(1, len(lines))
    alloc = _make_id_allocator(workspace, rel_path)
    mod_id = alloc("module", rel_path)
    nodes: list[dict[str, Any]] = []
    edge_hints: list[tuple[str, str, str]] = []
    imports: list[str] = []
    top_sigs: list[str] = []

    for idx, line in enumerate(lines):
        imp = _TS_IMPORT_RE.match(line)
        if imp:
            target = imp.group(1)
            imports.append(target)
            base = os.path.splitext(os.path.basename(target))[0]
            if base:
                edge_hints.append((mod_id, base, "imports"))
            continue

        m = _TS_DECL_RE.match(line)
        if not m:
            continue
        raw_kind = (m.group("kind") or "function").replace("async ", "").strip()
        name = m.group("name") or m.group("cname") or ""
        if not name:
            continue
        kind = "interface" if raw_kind in ("interface", "type", "enum") else (
            "class" if raw_kind == "class" else "function"
        )
        start_line = idx + 1
        end_line = _find_brace_end(lines, idx)
        sig = line.strip()[:220]
        top_sigs.append(sig)
        nid = alloc(kind, name)
        body = _slice_lines(lines, start_line, end_line)
        skel_lines = [sig]
        if end_line - start_line > 1:
            skel_lines.append(f"  // lines {start_line}-{end_line} ({end_line - start_line + 1} lines)")
        nodes.append({
            "id": nid,
            "kind": kind,
            "name": name,
            "file_path": rel_path,
            "start_line": start_line,
            "end_line": end_line,
            "signature": sig,
            "skeleton": "\n".join(skel_lines),
            "content": body,
            "symbol_key": name,
        })
        edge_hints.append((mod_id, nid, "contains"))
        for callee in set(_CALL_RE.findall(body)):
            if callee != name and callee not in _STOPWORDS:
                edge_hints.append((nid, callee, "calls"))

    mod_sig = f"module {rel_path}"
    mod_skel = [mod_sig]
    if imports:
        mod_skel.append("imports: " + ", ".join(imports[:20]))
    if top_sigs:
        mod_skel.append("declarations:")
        mod_skel.extend("  " + s for s in top_sigs[:40])
    nodes.insert(0, {
        "id": mod_id,
        "kind": "module",
        "name": rel_path,
        "file_path": rel_path,
        "start_line": 1,
        "end_line": n_lines,
        "signature": mod_sig,
        "skeleton": "\n".join(mod_skel),
        "content": text if len(text) <= 24000 else "\n".join(lines[:200]) + "\n// ... (expand with startLine or symbol nodes)",
        "symbol_key": os.path.splitext(os.path.basename(rel_path))[0],
    })
    return nodes, edge_hints


_MD_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def _parse_markdown(workspace: str, rel_path: str, text: str) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    lines = text.splitlines()
    n_lines = max(1, len(lines))
    alloc = _make_id_allocator(workspace, rel_path)
    mod_id = alloc("module", rel_path)
    headings: list[tuple[int, int, str]] = []
    in_fence = False
    for i, line in enumerate(lines):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _MD_HEADING_RE.match(line)
        if m:
            headings.append((i + 1, len(m.group(1)), m.group(2).strip()))

    nodes: list[dict[str, Any]] = []
    edge_hints: list[tuple[str, str, str]] = []
    outline: list[str] = []

    for idx, (s_ln, lvl, title) in enumerate(headings):
        e_ln = (headings[idx + 1][0] - 1) if idx + 1 < len(headings) else n_lines
        outline.append(f"{'  ' * (lvl - 1)}# {title} (L{s_ln}-L{e_ln})")
        body = _slice_lines(lines, s_ln, e_ln)
        preview = next((ln.strip() for ln in body.splitlines()[1:] if ln.strip()), "")
        nid = alloc("section", title)
        nodes.append({
            "id": nid,
            "kind": "section",
            "name": f"{os.path.basename(rel_path)} § {title}",
            "file_path": rel_path,
            "start_line": s_ln,
            "end_line": e_ln,
            "signature": f"{'#' * lvl} {title}",
            "skeleton": f"{'#' * lvl} {title}" + (f"\n{preview[:180]}" if preview else ""),
            "content": body,
            "symbol_key": title,
        })
        edge_hints.append((mod_id, nid, "contains"))
        for target in _MD_LINK_RE.findall(body):
            base = os.path.splitext(os.path.basename(target.split("#", 1)[0]))[0]
            if base:
                edge_hints.append((nid, base, "references"))

    doc_title = headings[0][2] if headings else os.path.basename(rel_path)
    nodes.insert(0, {
        "id": mod_id,
        "kind": "module",
        "name": rel_path,
        "file_path": rel_path,
        "start_line": 1,
        "end_line": n_lines,
        "signature": f"doc {rel_path} — {doc_title}"[:220],
        "skeleton": "\n".join([f"doc {rel_path}"] + outline[:40]),
        "content": text if len(text) <= 24000 else "\n".join(lines[:200]),
        "symbol_key": os.path.splitext(os.path.basename(rel_path))[0],
    })
    return nodes, edge_hints


def _parse_generic_file(workspace: str, rel_path: str, text: str) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    lines = text.splitlines()
    n_lines = max(1, len(lines))
    alloc = _make_id_allocator(workspace, rel_path)
    mod_id = alloc("module", rel_path)
    first_nonempty = next((ln.strip() for ln in lines[:12] if ln.strip()), "")
    sig = f"file {rel_path} ({n_lines} lines)" + (f" — {first_nonempty[:120]}" if first_nonempty else "")
    skel = "\n".join(lines[:15])
    return (
        [{
            "id": mod_id,
            "kind": "module",
            "name": rel_path,
            "file_path": rel_path,
            "start_line": 1,
            "end_line": n_lines,
            "signature": sig[:240],
            "skeleton": skel[:800],
            "content": text[:24000],
            "symbol_key": os.path.splitext(os.path.basename(rel_path))[0],
        }],
        [],
    )


def parse_file_nodes(workspace: str, rel_path: str, text: str) -> tuple[list[dict[str, Any]], list[tuple[str, str, str]]]:
    ext = os.path.splitext(rel_path)[1].lower()
    if ext in (".py", ".pyi"):
        return _parse_python(workspace, rel_path, text)
    if ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        return _parse_ts_js(workspace, rel_path, text)
    if ext in (".md", ".mdx"):
        return _parse_markdown(workspace, rel_path, text)
    return _parse_generic_file(workspace, rel_path, text)


# ---------------------------------------------------------------------------
# Workspace Incremental Indexer
# ---------------------------------------------------------------------------

def _iter_workspace_files(workspace: str) -> list[tuple[str, str, float, int]]:
    out: list[tuple[str, str, float, int]] = []
    ws_real = os.path.realpath(workspace)
    if not os.path.isdir(ws_real):
        return out
    for root, dirs, files in os.walk(ws_real):
        dirs[:] = sorted(
            d for d in dirs
            if d not in _SKIP_DIRS and not d.startswith(".")
        )
        for fname in sorted(files):
            if fname.startswith(".") or fname in _SKIP_FILES:
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext in _SKIP_SENSITIVE_EXTS:
                continue
            if ext not in _TEXT_EXTS and fname not in ("Dockerfile", "Makefile"):
                continue
            full = os.path.join(root, fname)
            if os.path.islink(full):
                continue
            try:
                st = os.stat(full)
            except OSError:
                continue
            if st.st_size == 0 or st.st_size > MAX_INDEXABLE_BYTES:
                continue
            rel = os.path.relpath(full, ws_real).replace(os.sep, "/")
            out.append((rel, full, st.st_mtime, st.st_size))
            if len(out) >= MAX_FILES_PER_WORKSPACE:
                return out
    return out


def _embed_text_for_node(node: dict[str, Any]) -> str:
    """Rich semantic representation of a node for embedding."""
    return "\n".join([
        f"{node['kind']} {node['name']}",
        f"path: {node['file_path']}",
        node.get("signature") or "",
        (node.get("skeleton") or "")[:900],
        (node.get("content") or "")[:1600],
    ])


def index_workspace(workspace: str, *, force: bool = False) -> dict[str, Any]:
    """Incrementally index (or force-reindex) a workspace into SQLite.
    Only changed/new/deleted files are re-parsed & re-embedded."""
    ws = os.path.realpath(workspace)
    if not os.path.isdir(ws):
        raise SemanticError(f"Workspace directory not found: {workspace}", 404)

    cfg = load_semantic_config_raw()
    expected_provider = (
        f"remote:{(cfg.get('embedModel') or 'default').strip()}"
        if (cfg.get("embedBaseUrl") or "").strip()
        else f"local-{int(cfg.get('localDim') or DEFAULT_LOCAL_DIM)}d"
    )

    with _index_lock:
        disk_files = _iter_workspace_files(ws)
        disk_map = {rel: (full, mtime, size) for rel, full, mtime, size in disk_files}

        with _db_lock:
            db = get_db()
            existing_files = {
                r["file_path"]: r
                for r in _rows(db.execute(
                    "SELECT file_path, mtime, size_bytes, content_hash FROM semantic_files WHERE workspace = ?",
                    (ws,),
                ))
            }
            existing_providers = {
                r["embed_provider"]
                for r in _rows(db.execute(
                    "SELECT DISTINCT embed_provider FROM semantic_nodes WHERE workspace = ? AND session_id IS NULL",
                    (ws,),
                ))
            }

        provider_changed = bool(existing_providers and expected_provider not in existing_providers)
        full_rebuild = force or provider_changed

        deleted_paths = set(existing_files.keys()) - set(disk_map.keys())
        changed_files: list[tuple[str, str, float, int]] = []
        for rel, (full, mtime, size) in disk_map.items():
            prev = existing_files.get(rel)
            if full_rebuild or prev is None or abs(float(prev["mtime"]) - mtime) > 1e-3 or int(prev["size_bytes"]) != size:
                changed_files.append((rel, full, mtime, size))

        parsed_by_file: dict[str, tuple[float, int, str, list[dict[str, Any]], list[tuple[str, str, str]]]] = {}
        all_new_nodes: list[dict[str, Any]] = []

        for rel, full, mtime, size in changed_files:
            try:
                with open(full, "rb") as fh:
                    raw_bytes = fh.read()
            except OSError:
                continue
            if b"\x00" in raw_bytes[:4096]:
                continue  # skip binary
            text = raw_bytes.decode("utf-8", "replace")
            fhash = _content_hash(text)
            prev = existing_files.get(rel)
            if not full_rebuild and prev and prev.get("content_hash") == fhash:
                # mtime touched without content change — update mtime only
                with _db_lock:
                    get_db().execute(
                        "UPDATE semantic_files SET mtime = ?, updated_at = datetime('now') WHERE workspace = ? AND file_path = ?",
                        (mtime, ws, rel),
                    )
                continue
            nodes, hints = parse_file_nodes(ws, rel, text)
            parsed_by_file[rel] = (mtime, size, fhash, nodes, hints)
            all_new_nodes.extend(nodes)

        actual_provider = expected_provider
        embeddings: list[list[float]] = []
        if all_new_nodes:
            embed_inputs = [_embed_text_for_node(n) for n in all_new_nodes]
            actual_provider, embeddings = embed_texts(embed_inputs, cfg)

        # Re-embed memory_turn nodes whenever embedding provider/dim changed so
        # code and conversation memory always share the exact same vector space.
        mem_to_reembed: list[dict[str, Any]] = []
        if full_rebuild:
            with _db_lock:
                mem_to_reembed = _rows(get_db().execute(
                    "SELECT id, name, signature, skeleton, embed_provider, embed_dim "
                    "FROM semantic_nodes WHERE workspace = ? AND session_id IS NOT NULL",
                    (ws,),
                ))
            if not all_new_nodes and mem_to_reembed:
                # Probe actual provider using memory nodes directly
                mem_inputs = [f"{r['name']}\n{r['signature']}\n{r['skeleton']}" for r in mem_to_reembed]
                actual_provider, mem_vecs = embed_texts(mem_inputs, cfg)
            elif mem_to_reembed:
                mem_inputs = [f"{r['name']}\n{r['signature']}\n{r['skeleton']}" for r in mem_to_reembed]
                _, mem_vecs = embed_texts(mem_inputs, cfg)
            else:
                mem_vecs = []
        else:
            mem_vecs = []

        with _db_lock:
            db = get_db()
            db.execute("BEGIN IMMEDIATE")
            try:
                # Remove deleted or re-parsed files' old code nodes & edge hints
                # (preserve `touched_in_turn` conversation memory edges across edits!)
                stale_paths = list(deleted_paths | set(parsed_by_file.keys()))
                if stale_paths:
                    db.executemany(
                        "DELETE FROM semantic_nodes WHERE workspace = ? AND file_path = ? AND session_id IS NULL",
                        [(ws, rel) for rel in stale_paths],
                    )
                    db.executemany(
                        "DELETE FROM semantic_edge_hints WHERE workspace = ? AND file_path = ?",
                        [(ws, rel) for rel in stale_paths],
                    )
                if deleted_paths:
                    db.executemany(
                        "DELETE FROM semantic_files WHERE workspace = ? AND file_path = ?",
                        [(ws, rel) for rel in deleted_paths],
                    )

                # Batch-insert updated file metadata, code nodes, and raw edge hints
                file_rows = []
                node_rows = []
                hint_rows = []
                emb_idx = 0
                for rel, (mtime, size, fhash, nodes, hints) in parsed_by_file.items():
                    file_rows.append((ws, rel, mtime, size, fhash))
                    for n in nodes:
                        vec = embeddings[emb_idx]
                        emb_idx += 1
                        node_rows.append((
                            n["id"], ws, n["kind"], n["name"], n["file_path"],
                            int(n["start_line"]), int(n["end_line"]),
                            n["signature"], n["skeleton"], n["content"],
                            _est_tokens(n["content"]), _content_hash(n["content"]),
                            actual_provider, len(vec), _pack_vec(vec), mtime,
                        ))
                    for src_id, target, rel_kind in hints:
                        hint_rows.append((ws, rel, src_id, target, rel_kind))

                if file_rows:
                    db.executemany(
                        "INSERT INTO semantic_files (workspace, file_path, mtime, size_bytes, content_hash, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, datetime('now')) "
                        "ON CONFLICT(workspace, file_path) DO UPDATE SET "
                        "mtime = excluded.mtime, size_bytes = excluded.size_bytes, "
                        "content_hash = excluded.content_hash, updated_at = datetime('now')",
                        file_rows,
                    )
                if node_rows:
                    db.executemany(
                        "INSERT OR REPLACE INTO semantic_nodes "
                        "(id, workspace, session_id, kind, name, file_path, start_line, end_line, "
                        "signature, skeleton, content, tokens_est, content_hash, embed_provider, embed_dim, embedding, mtime, updated_at) "
                        "VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
                        node_rows,
                    )
                if hint_rows:
                    db.executemany(
                        "INSERT OR IGNORE INTO semantic_edge_hints (workspace, file_path, src_id, target, relation) "
                        "VALUES (?, ?, ?, ?, ?)",
                        hint_rows,
                    )

                # Persist re-embedded memory_turn vectors when provider/dim changed
                if mem_to_reembed and mem_vecs:
                    db.executemany(
                        "UPDATE semantic_nodes SET embed_provider = ?, embed_dim = ?, embedding = ?, updated_at = datetime('now') "
                        "WHERE id = ?",
                        [
                            (actual_provider, len(mvec), _pack_vec(mvec), rec["id"])
                            for rec, mvec in zip(mem_to_reembed, mem_vecs)
                        ],
                    )

                # Rebuild structural edges from ALL workspace hints whenever any file changed/deleted
                # so cross-file incoming edges into edited files are never lost!
                if stale_paths:
                    db.execute(
                        "DELETE FROM semantic_edges WHERE workspace = ? AND relation != 'touched_in_turn'",
                        (ws,),
                    )
                    sym_to_ids: dict[str, list[str]] = defaultdict(list)
                    known_ids: set[str] = set()
                    for row in _rows(db.execute(
                        "SELECT id, name, file_path, kind FROM semantic_nodes WHERE workspace = ? AND session_id IS NULL",
                        (ws,),
                    )):
                        known_ids.add(row["id"])
                        short = row["name"].split(".")[-1]
                        sym_to_ids[short].append(row["id"])
                        if row["kind"] == "module":
                            stem = os.path.splitext(os.path.basename(row["file_path"]))[0]
                            sym_to_ids[stem].append(row["id"])
                            mod_dotted = os.path.splitext(row["file_path"])[0].replace("/", ".")
                            sym_to_ids[mod_dotted].append(row["id"])

                    # Prune dangling touched_in_turn edges whose destination code node no longer exists
                    dangling = [
                        (ws, row["src_id"], row["dst_id"])
                        for row in _rows(db.execute(
                            "SELECT src_id, dst_id FROM semantic_edges WHERE workspace = ? AND relation = 'touched_in_turn'",
                            (ws,),
                        ))
                        if row["dst_id"] not in known_ids
                    ]
                    if dangling:
                        db.executemany(
                            "DELETE FROM semantic_edges WHERE workspace = ? AND src_id = ? AND dst_id = ? AND relation = 'touched_in_turn'",
                            dangling,
                        )

                    edge_rows: list[tuple[str, str, str, str]] = []
                    stored_hints = _rows(db.execute(
                        "SELECT src_id, target, relation FROM semantic_edge_hints WHERE workspace = ?",
                        (ws,),
                    ))
                    for h in stored_hints:
                        src_id = h["src_id"]
                        target = h["target"]
                        rel_kind = h["relation"]
                        if src_id not in known_ids:
                            continue
                        if target in known_ids:
                            if target != src_id:
                                edge_rows.append((ws, src_id, target, rel_kind))
                        else:
                            targets = sym_to_ids.get(target) or sym_to_ids.get(target.split(".")[-1]) or []
                            for tid in targets[:4]:
                                if tid != src_id:
                                    edge_rows.append((ws, src_id, tid, rel_kind))
                    if edge_rows:
                        db.executemany(
                            "INSERT OR IGNORE INTO semantic_edges (workspace, src_id, dst_id, relation, weight) VALUES (?, ?, ?, ?, 1.0)",
                            edge_rows,
                        )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

        return workspace_stats(ws, reindexed_files=len(parsed_by_file), deleted_files=len(deleted_paths))


def workspace_stats(
    workspace: str,
    *,
    session_id: Optional[str] = None,
    reindexed_files: int = 0,
    deleted_files: int = 0,
) -> dict[str, Any]:
    ws = os.path.realpath(workspace)
    with _db_lock:
        db = get_db()
        by_kind = {
            r["kind"]: int(r["c"])
            for r in _rows(db.execute(
                "SELECT kind, COUNT(*) AS c FROM semantic_nodes WHERE workspace = ? AND session_id IS NULL GROUP BY kind",
                (ws,),
            ))
        }
        files_count = int(_row(db.execute(
            "SELECT COUNT(*) AS c FROM semantic_files WHERE workspace = ?", (ws,)
        ))["c"])
        edges_count = int(_row(db.execute(
            "SELECT COUNT(*) AS c FROM semantic_edges WHERE workspace = ?", (ws,)
        ))["c"])
        prov_row = _row(db.execute(
            "SELECT embed_provider, embed_dim FROM semantic_nodes WHERE workspace = ? AND session_id IS NULL LIMIT 1",
            (ws,),
        ))
        mem_count = 0
        if session_id:
            mem_count = int(_row(db.execute(
                "SELECT COUNT(*) AS c FROM semantic_nodes WHERE session_id = ?", (session_id,)
            ))["c"])
    return {
        "workspace": ws,
        "files": files_count,
        "nodes": sum(by_kind.values()),
        "byKind": by_kind,
        "edges": edges_count,
        "memoryNodes": mem_count,
        "embedProvider": prov_row["embed_provider"] if prov_row else get_semantic_config()["activeProvider"],
        "embedDim": int(prov_row["embed_dim"]) if prov_row else 0,
        "reindexedFiles": reindexed_files,
        "deletedFiles": deleted_files,
    }


def _maybe_auto_index(workspace: str) -> None:
    cfg = load_semantic_config_raw()
    if cfg.get("autoIndexOnQuery", True):
        index_workspace(workspace, force=False)


# ---------------------------------------------------------------------------
# Vector-Space & Graph Reasoning Primitives
# ---------------------------------------------------------------------------

def _load_candidate_nodes(
    workspace: str,
    *,
    session_id: Optional[str] = None,
    kind: Optional[str] = None,
    include_memory: bool = True,
) -> list[dict[str, Any]]:
    ws = os.path.realpath(workspace)
    with _db_lock:
        db = get_db()
        if include_memory and session_id:
            sql = (
                "SELECT id, workspace, session_id, kind, name, file_path, start_line, end_line, "
                "signature, skeleton, tokens_est, embed_provider, embed_dim, embedding "
                "FROM semantic_nodes WHERE (workspace = ? AND session_id IS NULL) OR session_id = ?"
            )
            params: list[Any] = [ws, session_id]
        else:
            sql = (
                "SELECT id, workspace, session_id, kind, name, file_path, start_line, end_line, "
                "signature, skeleton, tokens_est, embed_provider, embed_dim, embedding "
                "FROM semantic_nodes WHERE workspace = ? AND session_id IS NULL"
            )
            params = [ws]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        rows = _rows(db.execute(sql, tuple(params)))
    for r in rows:
        r["_vec"] = _unpack_vec(r["embedding"])
    return rows


def _edge_counts(workspace: str, node_ids: list[str]) -> dict[str, tuple[int, int]]:
    if not node_ids:
        return {}
    ws = os.path.realpath(workspace)
    placeholders = ",".join("?" for _ in node_ids)
    with _db_lock:
        db = get_db()
        out_c = {
            r["src_id"]: int(r["c"])
            for r in _rows(db.execute(
                f"SELECT src_id, COUNT(*) AS c FROM semantic_edges WHERE workspace = ? AND src_id IN ({placeholders}) GROUP BY src_id",
                (ws, *node_ids),
            ))
        }
        in_c = {
            r["dst_id"]: int(r["c"])
            for r in _rows(db.execute(
                f"SELECT dst_id, COUNT(*) AS c FROM semantic_edges WHERE workspace = ? AND dst_id IN ({placeholders}) GROUP BY dst_id",
                (ws, *node_ids),
            ))
        }
    return {nid: (in_c.get(nid, 0), out_c.get(nid, 0)) for nid in node_ids}


def _compact_hit(node: dict[str, Any], score: float, edges: tuple[int, int] = (0, 0)) -> dict[str, Any]:
    return {
        "id": node["id"],
        "kind": node["kind"],
        "name": node["name"],
        "filePath": node["file_path"],
        "lines": [int(node["start_line"]), int(node["end_line"])],
        "tokensEst": int(node["tokens_est"]),
        "score": round(float(score), 4),
        "signature": (node.get("signature") or "")[:200],
        "inEdges": edges[0],
        "outEdges": edges[1],
    }


def _dominant_vector_space(nodes: list[dict[str, Any]]) -> tuple[str, int]:
    """Return the dominant (embed_provider, embed_dim) across code nodes (or all nodes)."""
    code = [n for n in nodes if n.get("kind") != "memory_turn"]
    pool = code or nodes
    counts = Counter((str(n.get("embed_provider") or ""), int(n.get("embed_dim") or len(n["_vec"]))) for n in pool)
    if not counts:
        return "local", DEFAULT_LOCAL_DIM
    return counts.most_common(1)[0][0]


def _project_2d_pca(vectors: list[Any], *, max_fit: int = 320, iters: int = 14) -> list[tuple[float, float]]:
    """Pure-stdlib deterministic 2D PCA projection via power iteration + deflation.
    Returns coordinates normalized into [-1.0, 1.0]."""
    n = len(vectors)
    if n == 0:
        return []
    if n == 1:
        return [(0.0, 0.0)]
    if n == 2:
        return [(-0.6, 0.0), (0.6, 0.0)]
    dim = len(vectors[0])
    if dim == 0:
        return [(0.0, 0.0) for _ in range(n)]

    # Deterministic stride subsample for covariance power-iteration fit
    if n > max_fit:
        step = n / float(max_fit)
        fit_vecs = [vectors[int(i * step)] for i in range(max_fit)]
    else:
        fit_vecs = vectors

    m = len(fit_vecs)
    mean = [0.0] * dim
    for v in fit_vecs:
        for d in range(dim):
            mean[d] += v[d]
    inv_m = 1.0 / m
    for d in range(dim):
        mean[d] *= inv_m

    centered = [[v[d] - mean[d] for d in range(dim)] for v in fit_vecs]

    def _power_axis(seed_idx: int, ortho: Optional[list[float]] = None) -> list[float]:
        # Deterministic seed vector
        u = [math.sin((d + 1) * (seed_idx + 1.6180339887)) for d in range(dim)]
        if ortho is not None:
            proj = _dot(u, ortho)
            u = [u[d] - proj * ortho[d] for d in range(dim)]
        u = _l2_normalize(u)
        for _ in range(iters):
            w = [0.0] * dim
            for row in centered:
                sc = _dot(row, u)
                if sc:
                    for d in range(dim):
                        w[d] += row[d] * sc
            if ortho is not None:
                proj = _dot(w, ortho)
                for d in range(dim):
                    w[d] -= proj * ortho[d]
            norm_sq = sum(x * x for x in w)
            if norm_sq <= 1e-12:
                break
            inv_n = 1.0 / math.sqrt(norm_sq)
            u = [x * inv_n for x in w]
        return u

    u1 = _power_axis(1)
    u2 = _power_axis(2, ortho=u1)

    raw_xy: list[tuple[float, float]] = []
    max_abs_x = 1e-9
    max_abs_y = 1e-9
    for v in vectors:
        if len(v) != dim:
            raw_xy.append((0.0, 0.0))
            continue
        x = _dot(v, u1) - _dot(mean, u1)
        y = _dot(v, u2) - _dot(mean, u2)
        if abs(x) > max_abs_x:
            max_abs_x = abs(x)
        if abs(y) > max_abs_y:
            max_abs_y = abs(y)
        raw_xy.append((x, y))

    return [(round(x / max_abs_x, 4), round(y / max_abs_y, 4)) for x, y in raw_xy]


def semantic_search(
    workspace: str,
    query: str,
    *,
    session_id: Optional[str] = None,
    kind: Optional[str] = None,
    limit: int = 10,
    include_memory: bool = True,
) -> dict[str, Any]:
    """Hybrid dense-vector + identifier BM25 search returning compact node hits."""
    q = (query or "").strip()
    if not q:
        raise SemanticError("query is required", 400)
    ws = os.path.realpath(workspace)
    _maybe_auto_index(ws)
    nodes = _load_candidate_nodes(ws, session_id=session_id, kind=kind, include_memory=include_memory)
    if not nodes:
        return {"query": q, "totalIndexed": 0, "hits": []}

    cfg = load_semantic_config_raw()
    node_provider, node_dim = _dominant_vector_space(nodes)
    if node_provider.startswith("remote:"):
        _, qvecs = embed_texts([q], cfg)
        qvec = qvecs[0] if len(qvecs[0]) == node_dim else _local_embed(q, dim=node_dim)
    else:
        qvec = _local_embed(q, dim=node_dim)

    q_tokens = [t for t in _split_identifiers(q) if t not in _STOPWORDS]
    q_token_set = set(q_tokens)
    q_lower = q.lower()

    # Document frequency for lightweight BM25-style identifier boost
    n_docs = len(nodes)
    df: Counter[str] = Counter()
    node_tok_sets: list[set[str]] = []
    for n in nodes:
        tset = set(_split_identifiers(f"{n['name']} {n['file_path']} {n['signature']}"))
        node_tok_sets.append(tset)
        for t in q_token_set:
            if t in tset:
                df[t] += 1

    scored: list[tuple[float, dict[str, Any]]] = []
    for n, tset in zip(nodes, node_tok_sets):
        cos = max(0.0, _dot(qvec, n["_vec"])) if len(n["_vec"]) == len(qvec) else 0.0
        lex = 0.0
        if q_token_set:
            matched = 0.0
            total_idf = 0.0
            for t in q_token_set:
                idf = math.log((n_docs + 1.0) / (df[t] + 1.0)) + 1.0
                total_idf += idf
                if t in tset:
                    matched += idf
            lex = matched / max(1e-9, total_idf)
        exact_bonus = 0.15 if q_lower in (n["name"] or "").lower() else 0.0
        # Slight boost for concrete code symbols/sections over coarse whole-file module nodes
        specificity = 0.04 if n["kind"] in ("function", "method", "class", "interface", "section", "memory_turn") else 0.0
        score = 0.62 * cos + 0.34 * lex + exact_bonus + specificity
        scored.append((score, n))

    scored.sort(key=lambda x: x[0], reverse=True)
    lim = max(1, min(30, int(limit or 10)))
    top = scored[:lim]
    ec = _edge_counts(ws, [n["id"] for _, n in top])
    return {
        "query": q,
        "totalIndexed": len(nodes),
        "embedProvider": node_provider,
        "hits": [_compact_hit(n, s, ec.get(n["id"], (0, 0))) for s, n in top],
    }


def semantic_map(
    workspace: str,
    *,
    session_id: Optional[str] = None,
    clusters: int = 8,
    include_memory: bool = True,
    max_points: int = 360,
    include_projection: bool = True,
) -> dict[str, Any]:
    """Deterministic spherical k-means++ conceptual clustering + 2D PCA vector
    space projection of the workspace and archived conversation memory."""
    ws = os.path.realpath(workspace)
    _maybe_auto_index(ws)
    nodes = _load_candidate_nodes(ws, session_id=session_id, include_memory=include_memory)
    if not nodes:
        return {
            "workspace": ws,
            "stats": workspace_stats(ws, session_id=session_id),
            "clusters": [],
            "memoryAnchors": [],
            "points": [],
            "graphEdges": [],
        }

    _dom_prov, dom_dim = _dominant_vector_space(nodes)
    code_nodes = [n for n in nodes if n["kind"] != "memory_turn" and len(n["_vec"]) == dom_dim]
    mem_nodes = [n for n in nodes if n["kind"] == "memory_turn"]
    if not code_nodes:
        code_nodes = [n for n in nodes if n["kind"] != "memory_turn"]
    if not code_nodes:
        return {
            "workspace": ws,
            "stats": workspace_stats(ws, session_id=session_id),
            "clusters": [],
            "memoryAnchors": [
                {
                    "id": m["id"],
                    "name": m["name"],
                    "signature": (m.get("signature") or "")[:180],
                    "tokensEst": int(m["tokens_est"]),
                }
                for m in mem_nodes[:12]
            ],
            "points": [],
            "graphEdges": [],
        }

    # Prefer symbol/section nodes for cleaner conceptual regions; fall back to modules if few symbols
    cluster_pool = [n for n in code_nodes if n["kind"] != "module"]
    if len(cluster_pool) < 4:
        cluster_pool = code_nodes

    k = max(1, min(int(clusters or 8), len(cluster_pool), 16))
    dim = len(cluster_pool[0]["_vec"])
    sorted_pool = [n for n in sorted(cluster_pool, key=lambda n: n["id"]) if len(n["_vec"]) == dim]
    if not sorted_pool:
        sorted_pool = sorted(cluster_pool, key=lambda n: n["id"])
        dim = len(sorted_pool[0]["_vec"])
    k = max(1, min(k, len(sorted_pool)))

    # Deterministic farthest-first seeding (k-means++ deterministic variant)
    centers: list[list[float]] = [list(sorted_pool[0]["_vec"])]
    while len(centers) < k:
        best_idx = 0
        best_min_sim = 2.0
        for idx, n in enumerate(sorted_pool):
            max_sim = max(_dot(n["_vec"], c) for c in centers)
            if max_sim < best_min_sim:
                best_min_sim = max_sim
                best_idx = idx
        centers.append(list(sorted_pool[best_idx]["_vec"]))

    # 6 Lloyd iterations of spherical k-means
    assignments = [0] * len(sorted_pool)
    for _ in range(6):
        changed = False
        for i, n in enumerate(sorted_pool):
            best_c = 0
            best_s = -2.0
            for ci, c in enumerate(centers):
                s = _dot(n["_vec"], c)
                if s > best_s:
                    best_s = s
                    best_c = ci
            if assignments[i] != best_c:
                assignments[i] = best_c
                changed = True
        if not changed:
            break
        sums = [[0.0] * dim for _ in range(k)]
        counts = [0] * k
        for i, ci in enumerate(assignments):
            v = sorted_pool[i]["_vec"]
            s_vec = sums[ci]
            for d in range(dim):
                s_vec[d] += v[d]
            counts[ci] += 1
        for ci in range(k):
            if counts[ci] > 0:
                centers[ci] = _l2_normalize(sums[ci])

    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for i, ci in enumerate(assignments):
        grouped[ci].append(sorted_pool[i])

    # Build human-readable cluster summaries
    global_terms: Counter[str] = Counter()
    for n in sorted_pool:
        for t in set(_split_identifiers(f"{n['name']} {n['file_path']}")):
            if t not in _STOPWORDS:
                global_terms[t] += 1

    cluster_out: list[dict[str, Any]] = []
    node_cluster_label: dict[str, str] = {}
    selected_for_plot: list[dict[str, Any]] = []
    seen_plot_ids: set[str] = set()
    budget = max(40, min(600, int(max_points or 360)))
    ordered_groups = sorted(grouped.items(), key=lambda kv: len(kv[1]), reverse=True)
    per_cluster_cap = max(8, budget // max(1, len(ordered_groups)))

    for ci, members in ordered_groups:
        cvec = centers[ci]
        cid_label = f"c-{ci + 1}"
        # Rank members closest to centroid
        members_scored = sorted(
            ((_dot(m["_vec"], cvec), m) for m in members),
            key=lambda x: x[0],
            reverse=True,
        )
        # Distinctive cluster label tokens (TF-IDF within cluster)
        local_terms: Counter[str] = Counter()
        dirs: Counter[str] = Counter()
        for m in members:
            node_cluster_label[m["id"]] = cid_label
            d = os.path.dirname(m["file_path"]) or "."
            dirs[d] += 1
            for t in set(_split_identifiers(f"{m['name']} {m['file_path']}")):
                if t not in _STOPWORDS and len(t) >= 3:
                    local_terms[t] += 1
        top_terms = sorted(
            local_terms.keys(),
            key=lambda t: local_terms[t] / (1.0 + math.log(1.0 + global_terms[t])),
            reverse=True,
        )[:4]
        top_dir = dirs.most_common(1)[0][0] if dirs else "."
        reps = [
            {
                "id": m["id"],
                "kind": m["kind"],
                "name": m["name"],
                "filePath": m["file_path"],
                "lines": [int(m["start_line"]), int(m["end_line"])],
                "signature": (m.get("signature") or "")[:140],
            }
            for _, m in members_scored[:5]
        ]
        cohesion = sum(s for s, _ in members_scored) / max(1, len(members_scored))
        cluster_out.append({
            "cluster": cid_label,
            "label": " / ".join(top_terms) if top_terms else top_dir,
            "primaryDir": top_dir,
            "nodeCount": len(members),
            "cohesion": round(cohesion, 3),
            "representatives": reps,
        })
        # Pick representative + spread members for 2D vector space visualization
        for _, m in members_scored[:per_cluster_cap]:
            if m["id"] not in seen_plot_ids and len(selected_for_plot) < budget:
                seen_plot_ids.add(m["id"])
                selected_for_plot.append(m)

    # Also include compatible memory_turn nodes in the 2D projection
    for m in mem_nodes[:30]:
        if len(m["_vec"]) == dim and m["id"] not in seen_plot_ids:
            seen_plot_ids.add(m["id"])
            selected_for_plot.append(m)

    points: list[dict[str, Any]] = []
    graph_edges: list[dict[str, str]] = []
    if include_projection:
        coords = _project_2d_pca([n["_vec"] for n in selected_for_plot])
        cluster_xy_acc: dict[str, list[tuple[float, float]]] = defaultdict(list)
        for n, (x, y) in zip(selected_for_plot, coords):
            cl = "memory" if n["kind"] == "memory_turn" else node_cluster_label.get(n["id"], "c-1")
            if cl != "memory":
                cluster_xy_acc[cl].append((x, y))
            points.append({
                "id": n["id"],
                "kind": n["kind"],
                "name": n["name"],
                "filePath": n["file_path"],
                "lines": [int(n["start_line"]), int(n["end_line"])],
                "signature": (n.get("signature") or "")[:140],
                "cluster": cl,
                "x": x,
                "y": y,
            })

        for c in cluster_out:
            pts = cluster_xy_acc.get(c["cluster"])
            if pts:
                c["cx"] = round(sum(p[0] for p in pts) / len(pts), 4)
                c["cy"] = round(sum(p[1] for p in pts) / len(pts), 4)
            else:
                c["cx"] = 0.0
                c["cy"] = 0.0

        # Fetch graph edges among projected points (capped for smooth SVG rendering)
        if seen_plot_ids:
            id_list = sorted(seen_plot_ids)
            ph = ",".join("?" for _ in id_list)
            with _db_lock:
                erows = _rows(get_db().execute(
                    f"SELECT src_id, dst_id, relation FROM semantic_edges "
                    f"WHERE workspace = ? AND src_id IN ({ph}) AND dst_id IN ({ph}) "
                    f"ORDER BY CASE relation WHEN 'touched_in_turn' THEN 0 WHEN 'calls' THEN 1 WHEN 'imports' THEN 2 ELSE 3 END "
                    f"LIMIT 260",
                    (ws, *id_list, *id_list),
                ))
            graph_edges = [
                {"src": r["src_id"], "dst": r["dst_id"], "relation": r["relation"]}
                for r in erows
            ]

    memory_anchors = [
        {
            "id": m["id"],
            "name": m["name"],
            "signature": (m.get("signature") or "")[:180],
            "tokensEst": int(m["tokens_est"]),
        }
        for m in mem_nodes[:12]
    ]

    return {
        "workspace": ws,
        "stats": workspace_stats(ws, session_id=session_id),
        "clusters": cluster_out,
        "memoryAnchors": memory_anchors,
        "points": points,
        "graphEdges": graph_edges,
    }


def semantic_navigate(
    workspace: str,
    mode: str,
    *,
    session_id: Optional[str] = None,
    node_id: Optional[str] = None,
    target_id: Optional[str] = None,
    toward: Optional[list[str]] = None,
    away: Optional[list[str]] = None,
    relation: Optional[str] = None,
    beta: float = 0.65,
    limit: int = 10,
) -> dict[str, Any]:
    """Pure ID-driven vector-space & structural-graph navigation (no keywords!):
    - `near`: embedding k-nearest neighbors of `node_id`
    - `bridge`: nodes sitting geometrically between `node_id` and `target_id`
    - `steer`: Rocchio vector arithmetic (`mean(toward) - beta * mean(away)`)
    - `graph`: structural incoming & outgoing edges (`imports`, `calls`, `contains`, `touched_in_turn`)
    """
    m = (mode or "").strip().lower()
    if m not in ("near", "bridge", "steer", "graph"):
        raise SemanticError('mode must be one of "near", "bridge", "steer", "graph"', 400)

    ws = os.path.realpath(workspace)
    _maybe_auto_index(ws)
    nodes = _load_candidate_nodes(ws, session_id=session_id, include_memory=True)
    by_id = {n["id"]: n for n in nodes}
    lim = max(1, min(30, int(limit or 10)))

    if m == "graph":
        if not node_id or node_id not in by_id:
            raise SemanticError(f'Node "{node_id}" not found in semantic index', 404)
        with _db_lock:
            db = get_db()
            if relation:
                out_rows = _rows(db.execute(
                    "SELECT dst_id AS id, relation, weight FROM semantic_edges WHERE workspace = ? AND src_id = ? AND relation = ?",
                    (ws, node_id, relation),
                ))
                in_rows = _rows(db.execute(
                    "SELECT src_id AS id, relation, weight FROM semantic_edges WHERE workspace = ? AND dst_id = ? AND relation = ?",
                    (ws, node_id, relation),
                ))
            else:
                out_rows = _rows(db.execute(
                    "SELECT dst_id AS id, relation, weight FROM semantic_edges WHERE workspace = ? AND src_id = ?",
                    (ws, node_id),
                ))
                in_rows = _rows(db.execute(
                    "SELECT src_id AS id, relation, weight FROM semantic_edges WHERE workspace = ? AND dst_id = ?",
                    (ws, node_id),
                ))
        outgoing = [
            {**_compact_hit(by_id[r["id"]], r["weight"]), "relation": r["relation"]}
            for r in out_rows if r["id"] in by_id
        ][:lim]
        incoming = [
            {**_compact_hit(by_id[r["id"]], r["weight"]), "relation": r["relation"]}
            for r in in_rows if r["id"] in by_id
        ][:lim]
        return {
            "mode": "graph",
            "anchor": _compact_hit(by_id[node_id], 1.0),
            "outgoing": outgoing,
            "incoming": incoming,
        }

    if m == "near":
        if not node_id or node_id not in by_id:
            raise SemanticError(f'Node "{node_id}" not found in semantic index', 404)
        anchor = by_id[node_id]
        avec = anchor["_vec"]
        adim = len(avec)
        scored = [
            (_dot(avec, n["_vec"]), n)
            for n in nodes
            if n["id"] != node_id and len(n["_vec"]) == adim
        ]
        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[:lim]
        ec = _edge_counts(ws, [n["id"] for _, n in top])
        return {
            "mode": "near",
            "anchor": _compact_hit(anchor, 1.0),
            "hits": [_compact_hit(n, s, ec.get(n["id"], (0, 0))) for s, n in top],
        }

    if m == "bridge":
        if not node_id or node_id not in by_id:
            raise SemanticError(f'Node "{node_id}" not found in semantic index', 404)
        if not target_id or target_id not in by_id:
            raise SemanticError(f'Target node "{target_id}" not found in semantic index', 404)
        a = by_id[node_id]
        b = by_id[target_id]
        va, vb = a["_vec"], b["_vec"]
        if len(va) != len(vb) or not va:
            raise SemanticError("Bridge nodes have mismatched embedding dimensions; rebuild the index", 409)
        dim = len(va)
        mid = _l2_normalize([va[i] + vb[i] for i in range(dim)])
        scored = []
        for n in nodes:
            if n["id"] in (node_id, target_id):
                continue
            v = n["_vec"]
            if len(v) != dim:
                continue
            sa = max(0.0, _dot(v, va))
            sb = max(0.0, _dot(v, vb))
            if sa <= 0.0 or sb <= 0.0:
                continue
            harmonic = (2.0 * sa * sb) / (sa + sb)
            mid_sim = max(0.0, _dot(v, mid))
            score = 0.65 * harmonic + 0.35 * mid_sim
            scored.append((score, sa, sb, n))
        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[:lim]
        ec = _edge_counts(ws, [n["id"] for _, _, _, n in top])
        return {
            "mode": "bridge",
            "from": _compact_hit(a, 1.0),
            "to": _compact_hit(b, 1.0),
            "hits": [
                {
                    **_compact_hit(n, s, ec.get(n["id"], (0, 0))),
                    "simFrom": round(sa, 3),
                    "simTo": round(sb, 3),
                }
                for s, sa, sb, n in top
            ],
        }

    # mode == "steer" (Rocchio vector arithmetic)
    pos_ids = [nid for nid in (toward or []) if nid in by_id]
    if not pos_ids:
        raise SemanticError("steer requires at least one valid node ID in toward", 400)
    dim = len(by_id[pos_ids[0]]["_vec"])
    pos_ids = [nid for nid in pos_ids if len(by_id[nid]["_vec"]) == dim]
    neg_ids = [nid for nid in (away or []) if nid in by_id and len(by_id[nid]["_vec"]) == dim]
    qvec = [0.0] * dim
    for nid in pos_ids:
        v = by_id[nid]["_vec"]
        for i in range(dim):
            qvec[i] += v[i] / len(pos_ids)
    b_val = max(0.0, min(2.0, float(beta)))
    if neg_ids:
        for nid in neg_ids:
            v = by_id[nid]["_vec"]
            for i in range(dim):
                qvec[i] -= b_val * (v[i] / len(neg_ids))
    qvec = _l2_normalize(qvec)
    exclude = set(pos_ids) | set(neg_ids)
    scored = [
        (_dot(qvec, n["_vec"]), n)
        for n in nodes
        if n["id"] not in exclude and len(n["_vec"]) == dim
    ]
    scored.sort(key=lambda x: x[0], reverse=True)
    top = scored[:lim]
    ec = _edge_counts(ws, [n["id"] for _, n in top])
    return {
        "mode": "steer",
        "toward": pos_ids,
        "away": neg_ids,
        "hits": [_compact_hit(n, s, ec.get(n["id"], (0, 0))) for s, n in top],
    }


def _safe_workspace_file(ws_real: str, rel_path: str) -> Optional[str]:
    if not rel_path or rel_path == "conversation":
        return None
    cand = os.path.realpath(os.path.join(ws_real, rel_path))
    if cand == ws_real or not cand.startswith(ws_real + os.sep):
        return None
    return cand if os.path.isfile(cand) else None


def semantic_expand(
    workspace: str,
    node_ids: list[str],
    *,
    session_id: Optional[str] = None,
    level: str = "full",
    max_lines: int = 160,
    start_line: Optional[int] = None,
) -> dict[str, Any]:
    """Progressive zoom on specific Node IDs:
    - `signature`: one-line header + line range
    - `skeleton`: docstring + outline / method signatures
    - `full`: exact AST-bounded (or paginated live-disk) source code with `L<n>:` line numbers
    """
    lvl = (level or "full").strip().lower()
    if lvl not in ("signature", "skeleton", "full"):
        raise SemanticError('level must be "signature", "skeleton", or "full"', 400)
    ids = [str(i).strip() for i in (node_ids or []) if str(i).strip()][:12]
    if not ids:
        raise SemanticError("nodeIds must be a non-empty list", 400)
    ws = os.path.realpath(workspace)
    _maybe_auto_index(ws)
    placeholders = ",".join("?" for _ in ids)
    with _db_lock:
        db = get_db()
        rows = _rows(db.execute(
            f"SELECT id, workspace, session_id, kind, name, file_path, start_line, end_line, "
            f"signature, skeleton, content, tokens_est "
            f"FROM semantic_nodes WHERE id IN ({placeholders}) "
            f"AND ((workspace = ? AND session_id IS NULL) OR session_id = ?)",
            (*ids, ws, session_id or ""),
        ))
    by_id = {r["id"]: r for r in rows}
    cap = max(20, min(600, int(max_lines or 160)))
    req_start = int(start_line) if start_line is not None and int(start_line) > 0 else None
    expanded: list[dict[str, Any]] = []
    missing: list[str] = []

    for nid in ids:
        row = by_id.get(nid)
        if not row:
            missing.append(nid)
            continue
        node_start = int(row["start_line"])
        node_end = int(row["end_line"])
        total_lines = max(1, node_end - node_start + 1)
        shown_start = node_start
        shown_end = node_end
        has_more = False
        next_start: Optional[int] = None

        if lvl == "signature":
            body = row["signature"]
        elif lvl == "skeleton":
            body = row["skeleton"] or row["signature"]
        else:
            if row["kind"] == "memory_turn":
                raw_lines = (row["content"] or "").splitlines()
                total_lines = len(raw_lines)
                offset_idx = max(0, (req_start - 1) if req_start else 0)
                shown = raw_lines[offset_idx : offset_idx + cap]
                shown_start = offset_idx + 1
                shown_end = offset_idx + len(shown)
                has_more = (offset_idx + len(shown)) < len(raw_lines)
                next_start = (shown_end + 1) if has_more else None
                body = "\n".join(shown)
                if has_more:
                    body += f"\n... ({len(raw_lines) - (offset_idx + len(shown))} more lines; pass startLine={next_start})"
            else:
                disk_path = _safe_workspace_file(ws, row["file_path"])
                source_lines: Optional[list[str]] = None
                if disk_path:
                    try:
                        with open(disk_path, "r", encoding="utf-8", errors="replace") as fh:
                            file_lines = fh.read().splitlines()
                        s_idx = max(0, node_start - 1)
                        e_idx = min(len(file_lines), max(node_start, node_end))
                        source_lines = file_lines[s_idx:e_idx]
                    except OSError:
                        source_lines = None
                if source_lines is None:
                    source_lines = (row["content"] or "").splitlines()
                total_lines = len(source_lines)
                eff_start = max(node_start, req_start) if req_start else node_start
                rel_offset = max(0, eff_start - node_start)
                shown = source_lines[rel_offset : rel_offset + cap]
                shown_start = node_start + rel_offset
                shown_end = shown_start + max(0, len(shown) - 1)
                remaining = len(source_lines) - (rel_offset + len(shown))
                has_more = remaining > 0
                next_start = (shown_end + 1) if has_more else None
                body = "\n".join(f"L{shown_start + idx}: {ln}" for idx, ln in enumerate(shown))
                if has_more:
                    body += f"\n... ({remaining} more lines; pass startLine={next_start})"

        entry: dict[str, Any] = {
            "id": row["id"],
            "kind": row["kind"],
            "name": row["name"],
            "filePath": row["file_path"],
            "lines": [node_start, node_end],
            "shownRange": [shown_start, shown_end],
            "totalLines": total_lines,
            "hasMore": has_more,
            "level": lvl,
            "tokensEst": _est_tokens(body),
            "text": body,
        }
        if next_start is not None:
            entry["nextStartLine"] = next_start
        expanded.append(entry)

    return {"level": lvl, "nodes": expanded, "missing": missing}


# ---------------------------------------------------------------------------
# Semantic Conversation Compaction & Memory Recall
# ---------------------------------------------------------------------------

_NODE_ID_RE = re.compile(r"\b[nm]-[0-9a-f]{10}\b")
_FILE_PATH_RE = re.compile(r"\b(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,8}\b")


def _extract_turn_text(msg: dict[str, Any]) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "text" and isinstance(blk.get("text"), str):
                parts.append(blk["text"].strip())
            elif btype == "toolCall":
                name = blk.get("name") or "tool"
                args = blk.get("arguments") or {}
                try:
                    arg_s = json.dumps(args, ensure_ascii=False)[:220]
                except Exception:
                    arg_s = ""
                parts.append(f"[call {name}({arg_s})]")
        return "\n".join(p for p in parts if p)
    return ""


def _extract_untruncated_anchors(msg: dict[str, Any], ws: str) -> tuple[list[str], list[str]]:
    """Extract all node IDs and file paths from a message BEFORE any truncation,
    including structured `toolCall.arguments` fields."""
    raw_chunks: list[str] = []
    explicit_paths: list[str] = []
    explicit_ids: list[str] = []
    content = msg.get("content")
    if isinstance(content, str):
        raw_chunks.append(content)
    elif isinstance(content, list):
        for blk in content:
            if not isinstance(blk, dict):
                continue
            btype = blk.get("type")
            if btype == "text" and isinstance(blk.get("text"), str):
                raw_chunks.append(blk["text"])
            elif btype == "toolCall":
                args = blk.get("arguments")
                if isinstance(args, dict):
                    for pk in ("path", "file_path", "filePath"):
                        pv = args.get(pk)
                        if isinstance(pv, str) and pv.strip():
                            rel = (
                                os.path.relpath(os.path.realpath(pv), ws).replace(os.sep, "/")
                                if os.path.isabs(pv)
                                else pv.strip().lstrip("./")
                            )
                            explicit_paths.append(rel)
                    for ik in ("nodeId", "targetId"):
                        iv = args.get(ik)
                        if isinstance(iv, str) and _NODE_ID_RE.fullmatch(iv.strip()):
                            explicit_ids.append(iv.strip())
                    for lk in ("nodeIds", "toward", "away"):
                        lv = args.get(lk)
                        if isinstance(lv, list):
                            for item in lv:
                                if isinstance(item, str) and _NODE_ID_RE.fullmatch(item.strip()):
                                    explicit_ids.append(item.strip())
                    try:
                        raw_chunks.append(json.dumps(args, ensure_ascii=False))
                    except Exception:
                        pass
    blob = "\n".join(raw_chunks)
    found_ids = list(dict.fromkeys(explicit_ids + _NODE_ID_RE.findall(blob)))
    found_paths = list(dict.fromkeys(explicit_paths + [p.lstrip("./") for p in _FILE_PATH_RE.findall(blob)]))
    return found_ids, found_paths


def semantic_compact_conversation(
    session_id: str,
    workspace: str,
    messages: list[dict[str, Any]],
    *,
    previous_summary: str = "",
    file_ops: Optional[dict[str, Any]] = None,
    tokens_before: int = 0,
    custom_instructions: str = "",
) -> dict[str, Any]:
    """Semantically compact older conversation turns into:
    1. Indexed `memory_turn` semantic nodes (with vectors + `touched_in_turn`
       graph edges to every code symbol ID referenced or modified).
    2. A compact, high-signal Markdown summary carrying a **Semantic Working Set**
       of exact Node IDs + signatures + Archived Turn Anchors so resuming never
       has to re-read whole files from scratch.
    """
    ws = os.path.realpath(workspace)
    if os.path.isdir(ws):
        _maybe_auto_index(ws)

    # Group messages into user-led turn clusters so each memory anchor is coherent
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "")
        if role == "user" and current:
            groups.append(current)
            current = [msg]
        else:
            current.append(msg)
    if current:
        groups.append(current)

    with _db_lock:
        db = get_db()
        row = _row(db.execute(
            "SELECT COALESCE(MAX(seq), 0) AS m FROM semantic_compactions WHERE session_id = ?",
            (session_id,),
        ))
        comp_seq = int((row or {}).get("m") or 0) + 1
        existing_ws_nodes = {
            r["id"]: r
            for r in _rows(db.execute(
                "SELECT id, kind, name, file_path, start_line, end_line, signature "
                "FROM semantic_nodes WHERE workspace = ? AND session_id IS NULL",
                (ws,),
            ))
        }
        mod_by_path = {
            r["file_path"]: r["id"]
            for r in existing_ws_nodes.values()
            if r["kind"] == "module"
        }

    cfg = load_semantic_config_raw()
    turn_records: list[dict[str, Any]] = []
    all_touched_node_ids: list[str] = []
    seen_touched: set[str] = set()
    all_touched_paths: set[str] = set()

    # Include files tracked by pi's CompactionPreparation.fileOps
    for key in ("read", "written", "edited", "readFiles", "modifiedFiles"):
        vals = (file_ops or {}).get(key)
        if isinstance(vals, list):
            for p in vals:
                if isinstance(p, str) and p.strip():
                    rel = os.path.relpath(os.path.realpath(p), ws).replace(os.sep, "/") if os.path.isabs(p) else p.strip().lstrip("./")
                    all_touched_paths.add(rel)

    for gidx, grp in enumerate(groups, start=1):
        user_texts: list[str] = []
        asst_texts: list[str] = []
        tool_notes: list[str] = []
        raw_blob_parts: list[str] = []
        untruncated_ids: list[str] = []
        untruncated_paths: list[str] = []
        for m in grp:
            role = str(m.get("role") or "")
            ids_m, paths_m = _extract_untruncated_anchors(m, ws)
            untruncated_ids.extend(ids_m)
            untruncated_paths.extend(paths_m)
            txt = _extract_turn_text(m)
            if not txt:
                continue
            raw_blob_parts.append(f"[{role}]: {txt[:1500]}")
            if role == "user":
                user_texts.append(txt[:500])
            elif role == "assistant":
                asst_texts.append(txt[:700])
            elif role in ("toolResult", "tool"):
                tname = str(m.get("toolName") or "tool")
                tool_notes.append(f"{tname}: {txt[:240]}")

        full_text = "\n".join(raw_blob_parts)
        if not full_text.strip():
            continue

        # Discover exact Node IDs & file paths touched in this turn group (untruncated!)
        touched_ids: list[str] = []
        for nid in untruncated_ids:
            if nid in existing_ws_nodes and nid not in touched_ids:
                touched_ids.append(nid)
        for fp in untruncated_paths:
            norm_fp = fp.lstrip("./")
            all_touched_paths.add(norm_fp)
            mid = mod_by_path.get(norm_fp)
            if mid and mid not in touched_ids:
                touched_ids.append(mid)

        for nid in touched_ids:
            if nid not in seen_touched:
                seen_touched.add(nid)
                all_touched_node_ids.append(nid)

        headline = (user_texts[0].splitlines()[0] if user_texts else (asst_texts[0].splitlines()[0] if asst_texts else f"Compaction #{comp_seq} turn {gidx}"))[:110]
        outcome = (asst_texts[-1].splitlines()[0] if asst_texts else "")[:160]
        digest_lines = [
            f"Compaction #{comp_seq} · Turn Group {gidx}: {headline}",
            f"User intent: {' | '.join(user_texts)[:500]}" if user_texts else "",
            f"Assistant outcome: {' | '.join(asst_texts)[:800]}" if asst_texts else "",
            f"Linked symbols: {', '.join(touched_ids)}" if touched_ids else "",
            ("Tools: " + "; ".join(tool_notes[:6])) if tool_notes else "",
        ]
        digest = "\n".join(ln for ln in digest_lines if ln)
        mem_id = "m-" + hashlib.sha256(f"{session_id}|{comp_seq}|{gidx}|{headline}".encode("utf-8")).hexdigest()[:10]
        turn_records.append({
            "id": mem_id,
            "name": f"C{comp_seq}·T{gidx}: {headline[:72]}",
            "signature": f"{headline}" + (f" → {outcome}" if outcome else ""),
            "skeleton": digest[:700],
            "content": full_text[:12000],
            "touched_ids": touched_ids,
        })

    # Map remaining file_ops paths to module nodes
    for fp in sorted(all_touched_paths):
        mid = mod_by_path.get(fp)
        if mid and mid not in seen_touched:
            seen_touched.add(mid)
            all_touched_node_ids.append(mid)

    # Embed & persist archived turn anchors + edges to touched code symbols
    if turn_records:
        embed_inputs = [f"{r['name']}\n{r['signature']}\n{r['skeleton']}" for r in turn_records]
        provider, vecs = embed_texts(embed_inputs, cfg)
        with _db_lock:
            db = get_db()
            db.execute("BEGIN IMMEDIATE")
            try:
                db.executemany(
                    "INSERT OR REPLACE INTO semantic_nodes "
                    "(id, workspace, session_id, kind, name, file_path, start_line, end_line, "
                    "signature, skeleton, content, tokens_est, content_hash, embed_provider, embed_dim, embedding, mtime, updated_at) "
                    "VALUES (?, ?, ?, 'memory_turn', ?, 'conversation', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, datetime('now'))",
                    [
                        (
                            rec["id"], ws, session_id, rec["name"], comp_seq, comp_seq,
                            rec["signature"][:240], rec["skeleton"], rec["content"],
                            _est_tokens(rec["content"]), _content_hash(rec["content"]),
                            provider, len(vec), _pack_vec(vec),
                        )
                        for rec, vec in zip(turn_records, vecs)
                    ],
                )
                touched_edge_rows = [
                    (ws, rec["id"], tid)
                    for rec in turn_records
                    for tid in rec["touched_ids"]
                ]
                if touched_edge_rows:
                    db.executemany(
                        "INSERT OR IGNORE INTO semantic_edges (workspace, src_id, dst_id, relation, weight) VALUES (?, ?, ?, 'touched_in_turn', 1.0)",
                        touched_edge_rows,
                    )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    # Build the Semantic Working Set (exact Node IDs + signatures, NOT full file dumps!)
    working_set = []
    for nid in all_touched_node_ids[:30]:
        info = existing_ws_nodes.get(nid)
        if info:
            working_set.append({
                "id": info["id"],
                "kind": info["kind"],
                "name": info["name"],
                "filePath": info["file_path"],
                "lines": [int(info["start_line"]), int(info["end_line"])],
                "signature": (info["signature"] or "")[:140],
            })

    # Compose compact semantic compaction summary Markdown
    md_parts = [f"## Semantic Compaction #{comp_seq}"]
    if custom_instructions.strip():
        md_parts.append(f"**Focus:** {custom_instructions.strip()}")
    if previous_summary.strip():
        md_parts.append("### Prior Summary (carried forward)\n" + previous_summary.strip()[:2500])

    if turn_records:
        md_parts.append("### Archived Conversation Turns (expand via `semantic_recall` or `semantic_expand`)")
        for r in turn_records:
            linked = f" [symbols: {', '.join(r['touched_ids'][:6])}]" if r["touched_ids"] else ""
            md_parts.append(f"- `{r['id']}` — {r['signature'][:180]}{linked}")

    if working_set:
        md_parts.append("### Semantic Working Set (exact code anchors — use `semantic_navigate` / `semantic_expand`)")
        for w in working_set:
            md_parts.append(
                f"- `{w['id']}` ({w['kind']}) `{w['name']}` — `{w['filePath']}:{w['lines'][0]}-{w['lines'][1]}` — `{w['signature']}`"
            )
    elif all_touched_paths:
        md_parts.append("### Touched Paths\n" + "\n".join(f"- `{p}`" for p in sorted(all_touched_paths)[:25]))

    summary_md = "\n\n".join(md_parts)
    comp_id = "sc-" + hashlib.sha256(f"{session_id}|{comp_seq}|{len(summary_md)}".encode("utf-8")).hexdigest()[:10]
    turn_ids = [r["id"] for r in turn_records]

    with _db_lock:
        get_db().execute(
            "INSERT INTO semantic_compactions "
            "(id, session_id, workspace, seq, summary_md, working_set_json, turn_node_ids_json, tokens_before) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                comp_id, session_id, ws, comp_seq, summary_md,
                json.dumps(working_set), json.dumps(turn_ids), int(tokens_before or 0),
            ),
        )

    return {
        "compactionId": comp_id,
        "seq": comp_seq,
        "summary": summary_md,
        "workingSet": working_set,
        "turnNodeIds": turn_ids,
        "archivedTurns": len(turn_records),
    }


def semantic_recall(
    session_id: str,
    workspace: str,
    *,
    query: str = "",
    limit: int = 8,
) -> dict[str, Any]:
    """Recall archived conversation turns from semantic compactions (ranked by
    semantic similarity if `query` is given, or most recent otherwise), including
    each turn's linked code symbol IDs."""
    ws = os.path.realpath(workspace)
    lim = max(1, min(25, int(limit or 8)))
    with _db_lock:
        db = get_db()
        rows = _rows(db.execute(
            "SELECT id, kind, name, file_path, start_line, end_line, signature, skeleton, tokens_est, embed_provider, embed_dim, embedding "
            "FROM semantic_nodes WHERE session_id = ? AND kind = 'memory_turn' ORDER BY start_line DESC, id ASC",
            (session_id,),
        ))
        comps = _rows(db.execute(
            "SELECT id, seq, tokens_before, created_at FROM semantic_compactions WHERE session_id = ? ORDER BY seq DESC LIMIT 10",
            (session_id,),
        ))

    if not rows:
        return {"sessionId": session_id, "query": query, "compactions": comps, "turns": []}

    for r in rows:
        r["_vec"] = _unpack_vec(r["embedding"])

    q = (query or "").strip()
    if q:
        cfg = load_semantic_config_raw()
        prov, dim = _dominant_vector_space(rows)
        if prov.startswith("remote:"):
            _, qvecs = embed_texts([q], cfg)
            qvec = qvecs[0] if len(qvecs[0]) == dim else _local_embed(q, dim=dim)
        else:
            qvec = _local_embed(q, dim=dim)
        scored = sorted(
            ((_dot(qvec, r["_vec"]) if len(r["_vec"]) == len(qvec) else 0.0, r) for r in rows),
            key=lambda x: x[0],
            reverse=True,
        )
        picked = scored[:lim]
    else:
        picked = [(1.0, r) for r in rows[:lim]]

    # Fetch linked code symbols (`touched_in_turn`)
    turn_ids = [r["id"] for _, r in picked]
    linked_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if turn_ids:
        ph = ",".join("?" for _ in turn_ids)
        with _db_lock:
            edges = _rows(get_db().execute(
                f"SELECT e.src_id, n.id, n.kind, n.name, n.file_path, n.start_line, n.end_line "
                f"FROM semantic_edges e JOIN semantic_nodes n ON n.id = e.dst_id "
                f"WHERE e.workspace = ? AND e.src_id IN ({ph}) AND e.relation = 'touched_in_turn'",
                (ws, *turn_ids),
            ))
        for e in edges:
            linked_map[e["src_id"]].append({
                "id": e["id"],
                "kind": e["kind"],
                "name": e["name"],
                "filePath": e["file_path"],
                "lines": [int(e["start_line"]), int(e["end_line"])],
            })

    return {
        "sessionId": session_id,
        "query": q,
        "compactions": comps,
        "turns": [
            {
                "id": r["id"],
                "name": r["name"],
                "compactionSeq": int(r["start_line"]),
                "score": round(float(s), 4),
                "signature": r["signature"],
                "skeleton": r["skeleton"],
                "tokensEst": int(r["tokens_est"]),
                "linkedSymbols": linked_map.get(r["id"], []),
            }
            for s, r in picked
        ],
    }
