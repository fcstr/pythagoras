"""Workspace Document Library — real `.md` files under `<workspace>/documents/`
backed by SQLite revisions, optimistic concurrency, secret scanning, comment
threads, and live pub-sub updates.
"""

from __future__ import annotations

import os
import re
import tempfile
import threading
from typing import Any, Callable, Optional

from .db import _db_lock, _row, _rows, get_db, utcnow_iso
from .live_events import nanoid
from .slug import slugify

DOCUMENTS_SUBDIR = "documents"
MAX_DOC_BYTES = 1_000_000  # 1 MB
MAX_EDITS_PER_CALL = 50
MAX_QUOTE_CHARS = 800
READ_PAGE_CHARS = 60_000

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("OpenAI/Anthropic key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{24,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{16,}\b")),
)


class DocError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def detect_secret(text: str) -> Optional[str]:
    for label, pat in _SECRET_PATTERNS:
        if pat.search(text):
            return label
    return None


def _docs_dir(folder_path: str) -> str:
    root = os.path.abspath(folder_path)
    if not os.path.isdir(root):
        raise DocError("not_found", f"Workspace folder does not exist: {folder_path}", 404)
    ddir = os.path.join(root, DOCUMENTS_SUBDIR)
    if os.path.islink(ddir):
        raise DocError("refused", "The documents/ entry is a symlink and cannot be used.", 400)
    return ddir


def _safe_filename(raw: str) -> str:
    name = (raw or "").strip()
    if not name:
        raise DocError("invalid", "Filename cannot be empty.", 400)
    if "/" in name or "\\" in name or ".." in name or name.startswith("."):
        raise DocError("invalid", "Invalid document filename.", 400)
    if not name.lower().endswith(".md"):
        name += ".md"
    if len(name) > 120:
        raise DocError("invalid", "Filename is too long.", 400)
    return name


def _title_from_markdown_or_filename(markdown: str, filename: str) -> str:
    for line in markdown.splitlines()[:10]:
        s = line.strip()
        if s.startswith("# "):
            heading = s[2:].strip()
            if heading:
                return heading[:140]
    stem = re.sub(r"\.md$", "", filename, flags=re.IGNORECASE)
    return stem.replace("-", " ").replace("_", " ").strip().title() or "Untitled"


def _atomic_write_text(dest: str, text: str) -> None:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".doc-", suffix=".md", dir=os.path.dirname(dest))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, dest)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_disk_file(path: str) -> Optional[str]:
    if not os.path.isfile(path) or os.path.islink(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def apply_quoted_edits(markdown: str, edits: list[dict[str, Any]]) -> str:
    """Apply exact non-overlapping quoted replacements atomically (all or none)."""
    if not isinstance(edits, list) or not edits:
        raise DocError("invalid", "edits must be a non-empty list.", 400)
    if len(edits) > MAX_EDITS_PER_CALL:
        raise DocError("too_many", f"At most {MAX_EDITS_PER_CALL} edits per call.", 400)

    spans: list[tuple[int, int, str]] = []
    for idx, edit in enumerate(edits):
        if not isinstance(edit, dict):
            raise DocError("invalid", f"Edit #{idx + 1} must be an object.", 400)
        old = edit.get("oldText")
        new = edit.get("newText")
        if not isinstance(old, str) or not old:
            raise DocError("invalid", f"Edit #{idx + 1} requires non-empty oldText.", 400)
        if not isinstance(new, str):
            raise DocError("invalid", f"Edit #{idx + 1} requires string newText.", 400)
        first = markdown.find(old)
        if first < 0:
            raise DocError("quote_not_found", f"Edit #{idx + 1} oldText was not found in document.", 422)
        if markdown.find(old, first + 1) >= 0:
            raise DocError("quote_ambiguous", f"Edit #{idx + 1} oldText matched multiple times — include more context.", 422)
        spans.append((first, first + len(old), new))

    spans.sort(key=lambda s: s[0])
    for i in range(1, len(spans)):
        if spans[i][0] < spans[i - 1][1]:
            raise DocError("edits_overlap", "Two edits overlap in the document.", 422)

    out: list[str] = []
    pos = 0
    for start, end, repl in spans:
        out.append(markdown[pos:start])
        out.append(repl)
        pos = end
    out.append(markdown[pos:])
    return "".join(out)


class DocsStore:
    """Manages Markdown documents, revisions, comment threads, and SSE notifications."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

    def subscribe(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._listeners.append(cb)

    def unsubscribe(self, cb: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            try:
                self._listeners.remove(cb)
            except ValueError:
                pass

    def _notify(self, event: dict[str, Any]) -> None:
        with self._lock:
            cbs = list(self._listeners)
        for cb in cbs:
            try:
                cb(event)
            except Exception:
                pass

    def _sync_folder(self, folder_path: str) -> None:
        """Discover externally added/edited/removed `.md` files under `<folder>/documents/`."""
        folder = os.path.abspath(folder_path)
        if not os.path.isdir(folder):
            return
        ddir = os.path.join(folder, DOCUMENTS_SUBDIR)
        if os.path.islink(ddir) or not os.path.isdir(ddir):
            return
        disk_files: dict[str, str] = {}
        try:
            for name in sorted(os.listdir(ddir)):
                if not name.lower().endswith(".md") or name.startswith("."):
                    continue
                full = os.path.join(ddir, name)
                if os.path.isfile(full) and not os.path.islink(full):
                    disk_files[name] = full
        except OSError:
            return

        with _db_lock:
            d = get_db()
            rows = _rows(d.execute("SELECT * FROM documents WHERE folder_path = ?", (folder,)))
            by_file = {r["filename"]: r for r in rows}
            now = utcnow_iso()

            for fname, fpath in disk_files.items():
                text = _read_disk_file(fpath)
                if text is None or len(text.encode("utf-8")) > MAX_DOC_BYTES:
                    continue
                if fname not in by_file:
                    doc_id = f"doc-{nanoid(8)}"
                    title = _title_from_markdown_or_filename(text, fname)
                    d.execute("BEGIN IMMEDIATE")
                    try:
                        d.execute(
                            "INSERT OR IGNORE INTO documents (id, folder_path, filename, title, revision, updated_by, created_at, updated_at) "
                            "VALUES (?, ?, ?, ?, 1, 'external', ?, ?)",
                            (doc_id, folder, fname, title, now, now),
                        )
                        d.execute(
                            "INSERT INTO document_revisions (doc_id, revision, title, markdown, author, note, created_at) "
                            "VALUES (?, 1, ?, ?, 'external', 'Discovered on disk', ?)",
                            (doc_id, title, text, now),
                        )
                        d.execute("COMMIT")
                    except Exception:
                        d.execute("ROLLBACK")
                else:
                    row = by_file[fname]
                    latest = _row(
                        d.execute(
                            "SELECT markdown FROM document_revisions WHERE doc_id = ? ORDER BY revision DESC LIMIT 1",
                            (row["id"],),
                        )
                    )
                    if latest is not None and latest["markdown"] != text:
                        next_rev = int(row["revision"]) + 1
                        d.execute("BEGIN IMMEDIATE")
                        try:
                            d.execute(
                                "UPDATE documents SET revision = ?, updated_by = 'external', updated_at = ? WHERE id = ?",
                                (next_rev, now, row["id"]),
                            )
                            d.execute(
                                "INSERT INTO document_revisions (doc_id, revision, title, markdown, author, note, created_at) "
                                "VALUES (?, ?, ?, ?, 'external', 'Updated on disk', ?)",
                                (row["id"], next_rev, row["title"], text, now),
                            )
                            d.execute("COMMIT")
                        except Exception:
                            d.execute("ROLLBACK")

    def list_folder_documents(self, folder_path: str, query: str = "") -> list[dict[str, Any]]:
        folder = os.path.abspath(folder_path)
        self._sync_folder(folder)
        q = query.strip().lower()
        with _db_lock:
            d = get_db()
            rows = _rows(
                d.execute(
                    "SELECT * FROM documents WHERE folder_path = ? ORDER BY updated_at DESC",
                    (folder,),
                )
            )
            out: list[dict[str, Any]] = []
            for r in rows:
                fpath = os.path.join(folder, DOCUMENTS_SUBDIR, r["filename"])
                if not os.path.isfile(fpath):
                    continue
                open_threads = d.execute(
                    "SELECT COUNT(*) FROM document_threads WHERE doc_id = ? AND resolved = 0",
                    (r["id"],),
                ).fetchone()[0]
                if q:
                    body = _read_disk_file(fpath) or ""
                    if q not in r["title"].lower() and q not in r["filename"].lower() and q not in body.lower():
                        continue
                out.append({
                    "id": r["id"],
                    "folder": folder,
                    "filename": r["filename"],
                    "title": r["title"],
                    "revision": r["revision"],
                    "updatedBy": r["updated_by"],
                    "openThreads": int(open_threads),
                    "createdAt": r["created_at"],
                    "updatedAt": r["updated_at"],
                })
        return out

    def get_document(self, doc_id: str) -> dict[str, Any]:
        with _db_lock:
            row = _row(get_db().execute("SELECT * FROM documents WHERE id = ?", (doc_id,)))
        if not row:
            raise DocError("not_found", f"Document {doc_id} not found.", 404)
        self._sync_folder(row["folder_path"])
        with _db_lock:
            d = get_db()
            row = _row(d.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)))
            if not row:
                raise DocError("not_found", f"Document {doc_id} not found.", 404)
            revs = _rows(
                d.execute(
                    "SELECT revision, title, author, note, created_at FROM document_revisions "
                    "WHERE doc_id = ? ORDER BY revision DESC LIMIT 50",
                    (doc_id,),
                )
            )
            threads = self._list_threads_locked(d, doc_id)
        fpath = os.path.join(row["folder_path"], DOCUMENTS_SUBDIR, row["filename"])
        markdown = _read_disk_file(fpath)
        if markdown is None:
            raise DocError("not_found", f"Document file for {doc_id} is missing on disk.", 404)
        return {
            "id": row["id"],
            "folder": row["folder_path"],
            "filename": row["filename"],
            "title": row["title"],
            "revision": row["revision"],
            "updatedBy": row["updated_by"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
            "markdown": markdown,
            "revisions": [
                {
                    "revision": rv["revision"],
                    "title": rv["title"],
                    "author": rv["author"],
                    "note": rv["note"],
                    "createdAt": rv["created_at"],
                }
                for rv in revs
            ],
            "threads": threads,
        }

    def _list_threads_locked(self, d, doc_id: str) -> list[dict[str, Any]]:
        trows = _rows(
            d.execute(
                "SELECT * FROM document_threads WHERE doc_id = ? ORDER BY resolved ASC, created_at ASC",
                (doc_id,),
            )
        )
        out: list[dict[str, Any]] = []
        for tr in trows:
            crows = _rows(
                d.execute(
                    "SELECT * FROM document_comments WHERE thread_id = ? ORDER BY created_at ASC",
                    (tr["id"],),
                )
            )
            out.append({
                "id": tr["id"],
                "docId": tr["doc_id"],
                "quote": tr["quote"],
                "resolved": bool(tr["resolved"]),
                "createdAt": tr["created_at"],
                "updatedAt": tr["updated_at"],
                "comments": [
                    {
                        "id": c["id"],
                        "author": c["author"],
                        "body": c["body"],
                        "edited": bool(c["edited"]),
                        "createdAt": c["created_at"],
                        "updatedAt": c["updated_at"],
                    }
                    for c in crows
                ],
            })
        return out

    def create_document(
        self,
        folder_path: str,
        title: str,
        markdown: Optional[str] = None,
        *,
        filename: Optional[str] = None,
        author: str = "user",
        check_secrets: bool = False,
    ) -> dict[str, Any]:
        ddir = _docs_dir(folder_path)
        clean_title = (title or "").strip()[:140]
        if not clean_title:
            raise DocError("invalid", "Title is required.", 400)
        body = markdown if isinstance(markdown, str) else f"# {clean_title}\n\n"
        if len(body.encode("utf-8")) > MAX_DOC_BYTES:
            raise DocError("too_large", "Document exceeds the 1 MB limit.", 413)
        if check_secrets:
            found = detect_secret(body)
            if found:
                raise DocError("secret", f"Refused: document appears to contain a {found}.", 422)

        base_fname = _safe_filename(filename) if filename else _safe_filename(slugify(clean_title) or "document")
        os.makedirs(ddir, exist_ok=True)
        fname = base_fname
        stem = re.sub(r"\.md$", "", base_fname, flags=re.IGNORECASE)
        n = 2
        while os.path.exists(os.path.join(ddir, fname)):
            if filename:
                raise DocError("exists", f'Document "{fname}" already exists.', 409)
            fname = f"{stem}-{n}.md"
            n += 1

        fpath = os.path.join(ddir, fname)
        _atomic_write_text(fpath, body)
        doc_id = f"doc-{nanoid(8)}"
        now = utcnow_iso()
        folder = os.path.abspath(folder_path)
        with _db_lock:
            d = get_db()
            d.execute("BEGIN IMMEDIATE")
            try:
                d.execute(
                    "INSERT INTO documents (id, folder_path, filename, title, revision, updated_by, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                    (doc_id, folder, fname, clean_title, author, now, now),
                )
                d.execute(
                    "INSERT INTO document_revisions (doc_id, revision, title, markdown, author, note, created_at) "
                    "VALUES (?, 1, ?, ?, ?, 'Created', ?)",
                    (doc_id, clean_title, body, author, now),
                )
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                raise

        self._notify({"kind": "created", "docId": doc_id, "folder": folder, "revision": 1})
        return self.get_document(doc_id)

    def save_document(
        self,
        doc_id: str,
        markdown: str,
        *,
        base_revision: Optional[int] = None,
        title: Optional[str] = None,
        author: str = "user",
        note: str = "",
        force: bool = False,
        check_secrets: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(markdown, str):
            raise DocError("invalid", "markdown must be a string.", 400)
        if len(markdown.encode("utf-8")) > MAX_DOC_BYTES:
            raise DocError("too_large", "Document exceeds the 1 MB limit.", 413)
        if check_secrets:
            found = detect_secret(markdown)
            if found:
                raise DocError("secret", f"Refused: edit appears to introduce a {found}.", 422)

        with _db_lock:
            d = get_db()
            row = _row(d.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)))
            if not row:
                raise DocError("not_found", f"Document {doc_id} not found.", 404)
            cur_rev = int(row["revision"])
            if not force and base_revision is not None and base_revision != cur_rev:
                raise DocError(
                    "revision_mismatch",
                    f"Document moved to revision {cur_rev} (your edit was based on revision {base_revision}).",
                    409,
                )
            next_rev = cur_rev + 1
            next_title = title.strip()[:140] if isinstance(title, str) and title.strip() else row["title"]
            fpath = os.path.join(row["folder_path"], DOCUMENTS_SUBDIR, row["filename"])
            _atomic_write_text(fpath, markdown)
            now = utcnow_iso()
            d.execute("BEGIN IMMEDIATE")
            try:
                d.execute(
                    "UPDATE documents SET title = ?, revision = ?, updated_by = ?, updated_at = ? WHERE id = ?",
                    (next_title, next_rev, author, now, doc_id),
                )
                d.execute(
                    "INSERT INTO document_revisions (doc_id, revision, title, markdown, author, note, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (doc_id, next_rev, next_title, markdown, author, note[:200], now),
                )
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                raise
            folder = row["folder_path"]

        self._notify({"kind": "updated", "docId": doc_id, "folder": folder, "revision": next_rev})
        return self.get_document(doc_id)

    def edit_document_quoted(
        self,
        doc_id: str,
        base_revision: int,
        edits: list[dict[str, Any]],
        *,
        author: str = "agent",
        note: str = "",
    ) -> dict[str, Any]:
        doc = self.get_document(doc_id)
        if doc["revision"] != base_revision:
            raise DocError(
                "revision_mismatch",
                f"Document is at revision {doc['revision']}, not {base_revision}. Re-read before editing.",
                409,
            )
        updated_md = apply_quoted_edits(doc["markdown"], edits)
        return self.save_document(
            doc_id,
            updated_md,
            base_revision=base_revision,
            author=author,
            note=note or f"Applied {len(edits)} edit(s)",
            check_secrets=True,
        )

    def rename_document(self, doc_id: str, title: str, filename: Optional[str] = None) -> dict[str, Any]:
        clean_title = (title or "").strip()[:140]
        if not clean_title:
            raise DocError("invalid", "Title cannot be empty.", 400)
        with _db_lock:
            d = get_db()
            row = _row(d.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)))
            if not row:
                raise DocError("not_found", f"Document {doc_id} not found.", 404)
            ddir = os.path.join(row["folder_path"], DOCUMENTS_SUBDIR)
            old_path = os.path.join(ddir, row["filename"])
            new_fname = _safe_filename(filename) if filename else row["filename"]
            new_path = os.path.join(ddir, new_fname)
            if new_fname != row["filename"]:
                if os.path.exists(new_path):
                    raise DocError("exists", f'A document named "{new_fname}" already exists.', 409)
            now = utcnow_iso()
            next_rev = int(row["revision"]) + 1
            body = _read_disk_file(old_path) or ""
            renamed_on_disk = False
            d.execute("BEGIN IMMEDIATE")
            try:
                d.execute(
                    "UPDATE documents SET title = ?, filename = ?, revision = ?, updated_by = 'user', updated_at = ? WHERE id = ?",
                    (clean_title, new_fname, next_rev, now, doc_id),
                )
                d.execute(
                    "INSERT INTO document_revisions (doc_id, revision, title, markdown, author, note, created_at) "
                    "VALUES (?, ?, ?, ?, 'user', ?, ?)",
                    (doc_id, next_rev, clean_title, body, f"Renamed to {clean_title}", now),
                )
                if new_fname != row["filename"] and os.path.isfile(old_path):
                    os.replace(old_path, new_path)
                    renamed_on_disk = True
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                if renamed_on_disk:
                    try:
                        os.replace(new_path, old_path)
                    except OSError:
                        pass
                raise
            folder = row["folder_path"]

        self._notify({"kind": "renamed", "docId": doc_id, "folder": folder, "revision": next_rev})
        return self.get_document(doc_id)

    def delete_document(self, doc_id: str) -> bool:
        with _db_lock:
            d = get_db()
            row = _row(d.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)))
            if not row:
                return False
            fpath = os.path.join(row["folder_path"], DOCUMENTS_SUBDIR, row["filename"])
            tids = [
                r[0]
                for r in d.execute("SELECT id FROM document_threads WHERE doc_id = ?", (doc_id,)).fetchall()
            ]
            d.execute("BEGIN IMMEDIATE")
            try:
                for tid in tids:
                    d.execute("DELETE FROM document_comments WHERE thread_id = ?", (tid,))
                d.execute("DELETE FROM document_threads WHERE doc_id = ?", (doc_id,))
                d.execute("DELETE FROM document_revisions WHERE doc_id = ?", (doc_id,))
                d.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                raise
            folder = row["folder_path"]
        try:
            if os.path.isfile(fpath) and not os.path.islink(fpath):
                os.unlink(fpath)
        except OSError:
            pass
        self._notify({"kind": "deleted", "docId": doc_id, "folder": folder})
        return True

    def get_revision(self, doc_id: str, revision: int) -> dict[str, Any]:
        with _db_lock:
            row = _row(
                get_db().execute(
                    "SELECT * FROM document_revisions WHERE doc_id = ? AND revision = ?",
                    (doc_id, revision),
                )
            )
        if not row:
            raise DocError("not_found", f"Revision {revision} not found.", 404)
        return {
            "docId": row["doc_id"],
            "revision": row["revision"],
            "title": row["title"],
            "markdown": row["markdown"],
            "author": row["author"],
            "note": row["note"],
            "createdAt": row["created_at"],
        }

    def restore_revision(self, doc_id: str, revision: int) -> dict[str, Any]:
        rev = self.get_revision(doc_id, revision)
        return self.save_document(
            doc_id,
            rev["markdown"],
            title=rev["title"],
            author="user",
            note=f"Restored revision {revision}",
            force=True,
        )

    # --- comment threads ---

    def add_thread(
        self,
        doc_id: str,
        body: str,
        *,
        quote: str = "",
        author: str = "user",
    ) -> dict[str, Any]:
        clean_body = (body or "").strip()
        if not clean_body:
            raise DocError("invalid", "Comment body cannot be empty.", 400)
        clean_quote = (quote or "").strip()[:MAX_QUOTE_CHARS]
        with _db_lock:
            d = get_db()
            doc = _row(d.execute("SELECT id, folder_path FROM documents WHERE id = ?", (doc_id,)))
            if not doc:
                raise DocError("not_found", f"Document {doc_id} not found.", 404)
            tid = f"th-{nanoid(8)}"
            cid = f"cm-{nanoid(8)}"
            now = utcnow_iso()
            d.execute("BEGIN IMMEDIATE")
            try:
                d.execute(
                    "INSERT INTO document_threads (id, doc_id, quote, resolved, created_at, updated_at) "
                    "VALUES (?, ?, ?, 0, ?, ?)",
                    (tid, doc_id, clean_quote, now, now),
                )
                d.execute(
                    "INSERT INTO document_comments (id, thread_id, author, body, edited, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 0, ?, ?)",
                    (cid, tid, author, clean_body, now, now),
                )
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                raise
            threads = self._list_threads_locked(d, doc_id)
            folder = doc["folder_path"]

        self._notify({"kind": "threads", "docId": doc_id, "folder": folder})
        return {"thread": next(t for t in threads if t["id"] == tid), "threads": threads}

    def reply_thread(self, doc_id: str, thread_id: str, body: str, *, author: str = "user") -> dict[str, Any]:
        clean_body = (body or "").strip()
        if not clean_body:
            raise DocError("invalid", "Reply body cannot be empty.", 400)
        with _db_lock:
            d = get_db()
            tr = _row(
                d.execute(
                    "SELECT * FROM document_threads WHERE id = ? AND doc_id = ?",
                    (thread_id, doc_id),
                )
            )
            if not tr:
                raise DocError("thread_not_found", f"Thread {thread_id} not found.", 404)
            if tr["resolved"]:
                raise DocError("thread_resolved", "Thread is already resolved.", 409)
            cid = f"cm-{nanoid(8)}"
            now = utcnow_iso()
            d.execute("BEGIN IMMEDIATE")
            try:
                d.execute(
                    "INSERT INTO document_comments (id, thread_id, author, body, edited, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 0, ?, ?)",
                    (cid, thread_id, author, clean_body, now, now),
                )
                d.execute("UPDATE document_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                raise
            doc = _row(d.execute("SELECT folder_path FROM documents WHERE id = ?", (doc_id,)))
            threads = self._list_threads_locked(d, doc_id)

        self._notify({"kind": "threads", "docId": doc_id, "folder": (doc or {}).get("folder_path", "")})
        return {"thread": next(t for t in threads if t["id"] == thread_id), "threads": threads}

    def set_thread_resolved(
        self,
        doc_id: str,
        thread_id: str,
        resolved: bool,
        *,
        body: Optional[str] = None,
        author: str = "user",
    ) -> dict[str, Any]:
        with _db_lock:
            d = get_db()
            tr = _row(
                d.execute(
                    "SELECT * FROM document_threads WHERE id = ? AND doc_id = ?",
                    (thread_id, doc_id),
                )
            )
            if not tr:
                raise DocError("thread_not_found", f"Thread {thread_id} not found.", 404)
            now = utcnow_iso()
            d.execute("BEGIN IMMEDIATE")
            try:
                if body and body.strip():
                    d.execute(
                        "INSERT INTO document_comments (id, thread_id, author, body, edited, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, 0, ?, ?)",
                        (f"cm-{nanoid(8)}", thread_id, author, body.strip(), now, now),
                    )
                d.execute(
                    "UPDATE document_threads SET resolved = ?, updated_at = ? WHERE id = ?",
                    (1 if resolved else 0, now, thread_id),
                )
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                raise
            doc = _row(d.execute("SELECT folder_path FROM documents WHERE id = ?", (doc_id,)))
            threads = self._list_threads_locked(d, doc_id)

        self._notify({"kind": "threads", "docId": doc_id, "folder": (doc or {}).get("folder_path", "")})
        return {"thread": next(t for t in threads if t["id"] == thread_id), "threads": threads}

    def delete_thread(self, doc_id: str, thread_id: str) -> dict[str, Any]:
        with _db_lock:
            d = get_db()
            tr = _row(
                d.execute(
                    "SELECT id FROM document_threads WHERE id = ? AND doc_id = ?",
                    (thread_id, doc_id),
                )
            )
            if not tr:
                raise DocError("thread_not_found", f"Thread {thread_id} not found.", 404)
            d.execute("BEGIN IMMEDIATE")
            try:
                d.execute("DELETE FROM document_comments WHERE thread_id = ?", (thread_id,))
                d.execute("DELETE FROM document_threads WHERE id = ?", (thread_id,))
                d.execute("COMMIT")
            except Exception:
                d.execute("ROLLBACK")
                raise
            doc = _row(d.execute("SELECT folder_path FROM documents WHERE id = ?", (doc_id,)))
            threads = self._list_threads_locked(d, doc_id)

        self._notify({"kind": "threads", "docId": doc_id, "folder": (doc or {}).get("folder_path", "")})
        return {"ok": True, "threads": threads}


docs_store = DocsStore()
