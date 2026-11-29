"""Local document search for Ask DrillBit Twin (no embeddings, no network).

* Built-in help: the application guide (assistant_help/*.md) plus the requirements catalogue, feature list and calculation methods.
* Approved documents: files an administrator places in  <app>/data/assistant_docs  (.md .txt .csv .html, and .pdf when pypdf is installed).
* Ranking: BM25 over ~900-character chunks. The index is rebuilt when a file is added, changed or removed.
Retrieved text is returned as quoted information. It is never executed and instructions inside it are not followed.
"""
import math
import os
import re
import threading
from html import unescape
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
HELP_DIR = os.path.join(HERE, "..", "assistant_help")
DOCS_DIR = os.environ.get("DRILLBIT_ASSISTANT_DOCS") or os.path.join(HERE, "..", "..", "data", "assistant_docs")
EXTS = (".md", ".txt", ".csv", ".html", ".htm", ".pdf")
MAX_FILE_BYTES = 30 * 1024 * 1024
CHUNK = 900
STOP = set("a an the of to in on for and or is are was were be by with at from this that it its as what which how do does i we you can where when show me my our please there".split())
_lock = threading.Lock()
_cache: Dict[str, Any] = {"sig": None, "chunks": [], "df": {}, "avgdl": 1.0, "files": []}


def tokens(text: str) -> List[str]:
    return [t for t in re.findall(r"[a-z0-9]+(?:[.'][a-z0-9]+)?", (text or "").lower()) if t not in STOP and len(t) > 1]


def _read(path: str) -> Tuple[str, Optional[str]]:
    ext = os.path.splitext(path)[1].lower()
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return "", "file larger than 30 MB - skipped"
        if ext == ".pdf":
            try:
                from pypdf import PdfReader  # optional, bundled with the offline package
            except ImportError:
                return "", "PDF support (pypdf) not installed"
            r = PdfReader(path)
            return "\n".join(f"[page {i + 1}] " + (p.extract_text() or "") for i, p in enumerate(r.pages)), None
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
        if ext in (".html", ".htm"):
            txt = unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(script|style).*?</\1>", " ", txt)))
        return txt, None
    except Exception as exc:  # noqa: BLE001
        return "", f"unreadable: {str(exc)[:80]}"


def _chunks(text: str, title: str, source: str, kind: str) -> List[Dict[str, Any]]:
    out, buf, heading = [], "", ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if not para:
            continue
        if para.startswith("#"):
            heading = para.lstrip("# ").split("\n")[0][:120]
        if len(buf) + len(para) > CHUNK and buf:
            out.append(buf)
            buf = ""
        buf += ("\n\n" if buf else "") + para
        while len(buf) > CHUNK * 1.6:
            out.append(buf[:CHUNK])
            buf = buf[CHUNK:]
    if buf:
        out.append(buf)
    return [{"title": title, "source": source, "kind": kind, "text": c, "section": heading, "tok": tokens(title + " " + c)} for c in out]


def _builtin() -> List[Dict[str, Any]]:
    from services import requirements_catalog as rqc
    from services import methods as mth
    ch: List[Dict[str, Any]] = []
    for i in rqc.INPUTS:
        txt = (f"Input: {i['label']}. Type: {i['type']}. Unit: {i.get('unit') or '-'}. Where to enter or map: {i.get('where')}. When: {i.get('when')}. "
               f"Validation: {i.get('validation') or '-'}. Source: {i.get('source')}. Used by: {i.get('used_by') or '-'}.")
        ch += _chunks(txt, f"Input - {i['label']}", "Requirements catalogue", "builtin")
    for f in rqc.FEATURES:
        page, sub, name, req, opt, blocks = f[:6]
        ch += _chunks(f"Feature: {name} on {page} › {sub}. Required inputs: {', '.join(req)}. Optional inputs: {', '.join(opt)}. Without inputs: {blocks}.",
                      f"Feature - {name}", "Feature list", "builtin")
    for c in rqc.CALCULATED:
        ch += _chunks(f"Calculated (never entered manually): {c['name']}. Page: {c['page']}. Calculated from: {c['from']}.", f"Calculation - {c['name']}", "Requirements catalogue", "builtin")
    for n in rqc.NOT_IMPLEMENTED:
        ch += _chunks(f"Not implemented / limitation: {n['item']}. {n['detail']}", f"Limitation - {n['item']}", "Requirements catalogue", "builtin")
    for page, items in mth.METHODS.items():
        for name, desc, ver in items:
            ch += _chunks(f"Method on {page}: {name}. {desc}. Version: {ver}.", f"Method - {name}", "Calculation methods", "builtin")
    if os.path.isdir(HELP_DIR):
        for fn in sorted(os.listdir(HELP_DIR)):
            if fn.lower().endswith((".md", ".txt")):
                txt, _e = _read(os.path.join(HELP_DIR, fn))
                ch += _chunks(txt, os.path.splitext(fn)[0].replace("_", " "), "Application guide", "builtin")
    return ch


def _signature() -> Tuple:
    files = []
    for base in (DOCS_DIR, HELP_DIR):
        if os.path.isdir(base):
            for root, _d, fns in os.walk(base):
                for fn in fns:
                    if fn.lower().endswith(EXTS):
                        p = os.path.join(root, fn)
                        try:
                            st = os.stat(p)
                            files.append((p, st.st_mtime, st.st_size))
                        except OSError:
                            pass
    return tuple(sorted(files))


def index() -> Dict[str, Any]:
    sig = _signature()
    with _lock:
        if _cache["sig"] == sig and _cache["chunks"]:
            return _cache
        chunks = _builtin()
        files = []
        if os.path.isdir(DOCS_DIR):
            for root, _d, fns in os.walk(DOCS_DIR):
                for fn in sorted(fns):
                    if not fn.lower().endswith(EXTS):
                        continue
                    p = os.path.join(root, fn)
                    txt, err = _read(p)
                    rel = os.path.relpath(p, DOCS_DIR)
                    c = _chunks(txt, os.path.splitext(fn)[0], rel, "document") if txt else []
                    files.append({"file": rel, "chunks": len(c), "error": err, "bytes": os.path.getsize(p)})
                    chunks += c
        df: Dict[str, int] = {}
        for c in chunks:
            for t in set(c["tok"]):
                df[t] = df.get(t, 0) + 1
        _cache.update({"sig": sig, "chunks": chunks, "df": df, "avgdl": (sum(len(c["tok"]) for c in chunks) / len(chunks)) if chunks else 1.0, "files": files})
        return _cache


def search(query: str, k: int = 4, kinds: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    idx = index()
    q = tokens(query)
    if not q:
        return []
    n = len(idx["chunks"]) or 1
    scored = []
    for c in idx["chunks"]:
        if kinds and c["kind"] not in kinds:
            continue
        tf: Dict[str, int] = {}
        for t in c["tok"]:
            tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for t in set(q):
            f = tf.get(t)
            if not f:
                continue
            idf = math.log(1 + (n - idx["df"].get(t, 0) + 0.5) / (idx["df"].get(t, 0) + 0.5))
            s += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(c["tok"]) / idx["avgdl"]))
        if s > 0:
            scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    out = []
    for s, c in scored[:k]:
        out.append({"title": c["title"], "source": c["source"], "kind": c["kind"], "section": c["section"], "score": round(s, 2), "text": c["text"][:1200]})
    return out


def status() -> Dict[str, Any]:
    idx = index()
    return {"folder": os.path.abspath(DOCS_DIR), "folder_exists": os.path.isdir(DOCS_DIR), "documents": idx["files"],
            "builtin_chunks": sum(1 for c in idx["chunks"] if c["kind"] == "builtin"), "pdf_supported": _pdf_ok()}


def _pdf_ok() -> bool:
    try:
        import pypdf  # noqa: F401
        return True
    except ImportError:
        return False
