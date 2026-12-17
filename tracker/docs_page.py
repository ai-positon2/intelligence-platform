"""The platform's context document, drawn as a page at /p2/docs.

The source of truth is the newest `docs/CONTEXT_FOR_NEW_CHAT_V<n>.md` in the repo. Nothing is copied or summarised: the page
renders that file, every line of it, so a new version (V33 and on) shows up by landing the file, with no edit here.

The Markdown is rendered on the server with markdown-it-py with raw HTML switched OFF (a `<script>` in the file is shown as text,
never run), tables are wrapped so a wide one scrolls inside the page, and every heading gets a stable id for links and the
contents list. The result is cached until the file changes.
"""
import os
import re
import threading

from markdown_it import MarkdownIt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ROOT, "docs")
_NAME = re.compile(r"^CONTEXT_FOR_NEW_CHAT_V(\d+)\.md$")
WORDS_PER_MINUTE = 220

_LOCK = threading.Lock()
_CACHE = {"key": None, "doc": None}


def find_doc(docs_dir=None):
    """(path, version number) of the newest context file, or None when there is none."""
    docs_dir = docs_dir or DOCS_DIR
    best = None
    try:
        names = os.listdir(docs_dir)
    except OSError:
        return None
    for n in names:
        m = _NAME.match(n)
        if m and (best is None or int(m.group(1)) > best[1]):
            best = (os.path.join(docs_dir, n), int(m.group(1)))
    return best


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:80].strip("-") or "section"


def short_label(text, limit=64):
    """A heading as the contents list shows it: without its trailing "(...)" aside, cut at a word boundary. The page keeps the full text."""
    t = re.split(r"\s+\(", text or "", maxsplit=1)[0].strip() or (text or "")
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
    return t


def _inline_text(token):
    """The plain words of a heading's inline token (code spans and bold keep their words, the marks go)."""
    out = []
    for c in (token.children or []):
        if c.type in ("text", "code_inline"):
            out.append(c.content)
        elif c.type in ("softbreak", "hardbreak"):
            out.append(" ")
    return "".join(out).strip()


def _renderer():
    md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": False}).enable(["table"])
    rules = md.renderer.rules

    def heading_open(tokens, idx, options, env):
        t = tokens[idx]
        hid = t.attrGet("id") or ""
        head = md.renderer.renderToken(tokens, idx, options, env)
        if t.tag in ("h2", "h3", "h4") and hid:
            head += '<a class="anchor" href="#%s" aria-label="Link to this section">#</a>' % hid
        return head

    def table_open(tokens, idx, options, env):
        return '<div class="tbl-wrap" tabindex="0">' + md.renderer.renderToken(tokens, idx, options, env)

    def table_close(tokens, idx, options, env):
        return md.renderer.renderToken(tokens, idx, options, env) + "</div>"

    def link_open(tokens, idx, options, env):
        t = tokens[idx]
        href = t.attrGet("href") or ""
        if re.match(r"^https?://", href, re.I):
            t.attrSet("target", "_blank")
            t.attrSet("rel", "noopener noreferrer")
        return md.renderer.renderToken(tokens, idx, options, env)

    rules["heading_open"] = heading_open
    rules["table_open"] = table_open
    rules["table_close"] = table_close
    rules["link_open"] = link_open
    return md


def render(text):
    """Markdown text -> {title, html, toc, words, minutes, sections}. `toc` is [{id, text, level, children:[...]}] for h2 > h3."""
    md = _renderer()
    tokens = md.parse(text)
    used, toc, title = {}, [], ""
    cur = None
    skip = None   # the first h1 is the page title, drawn by the page itself, so it is left out of the body
    for i, t in enumerate(tokens):
        if t.type != "heading_open":
            continue
        inline = tokens[i + 1]
        words = _inline_text(inline)
        if t.tag == "h1" and not title:
            title, skip = words, i
            continue
        base = slugify(words)
        n = used.get(base, 0)
        used[base] = n + 1
        hid = base if n == 0 else "%s-%d" % (base, n + 1)
        t.attrSet("id", hid)
        if t.tag == "h2":
            cur = {"id": hid, "text": words, "short": short_label(words), "level": 2, "children": []}
            toc.append(cur)
        elif t.tag == "h3":
            item = {"id": hid, "text": words, "short": short_label(words), "level": 3}
            if cur is None:
                cur = {"id": hid, "text": words, "short": short_label(words), "level": 2, "children": []}
                toc.append(cur)
            else:
                cur["children"].append(item)
    if skip is not None:
        del tokens[skip:skip + 3]
    html = md.renderer.render(tokens, md.options, {})
    words = len(text.split())
    return {
        "title": title or "Context",
        "html": html,
        "toc": toc,
        "words": words,
        "minutes": max(1, round(words / WORDS_PER_MINUTE)),
        "sections": sum(1 + len(s["children"]) for s in toc),
    }


def load(docs_dir=None):
    """The newest context file as a page document, cached until the file changes; None when there is no file."""
    found = find_doc(docs_dir)
    if not found:
        return None
    path, version = found
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    with _LOCK:
        if _CACHE["key"] == key and _CACHE["doc"]:
            return _CACHE["doc"]
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    doc = render(raw)
    doc.update({"raw": raw, "version": version, "filename": os.path.basename(path), "size_kb": round(len(raw.encode("utf-8")) / 1024)})
    with _LOCK:
        _CACHE["key"], _CACHE["doc"] = key, doc
    return doc
