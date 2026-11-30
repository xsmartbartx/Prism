"""Dashboard text tiles: a small, safe subset of Markdown rendered to HTML.

Supported: ``#``, ``##`` and ``###`` headings; paragraphs (a single newline is a line break);
bulleted (``- `` or ``* ``) and numbered (``1. ``) lists; ``**bold**``, ``*italic*`` or
``_italic_``, ```code```; and ``[links](https://…)`` to http(s) and mailto addresses (any
other link shows its text only). Everything else is text and is escaped, so no HTML or
script passes through. The web app renders the same subset (``web/src/components/Note.tsx``).
"""

from __future__ import annotations

import re
from html import escape

MAX_NOTE_CHARS = 4000

_INLINE = re.compile(
    r"(\*\*[^*\n]+\*\*"  # **bold**
    r"|\*[^*\s][^*\n]*\*"  # *italic*
    r"|_[^_\s][^_\n]*_"  # _italic_
    r"|`[^`\n]+`"  # `code`
    r"|\[[^\]\n]+\]\([^)\s]+\))"  # [label](url)
)
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_SAFE_URL = re.compile(r"^(https?://|mailto:)", re.IGNORECASE)
_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")


def _inline(text: str) -> str:
    out: list[str] = []
    for part in _INLINE.split(text):
        if not part:
            continue
        if not _INLINE.fullmatch(part):
            out.append(escape(part))
        elif part.startswith("**"):
            out.append(f"<strong>{escape(part[2:-2])}</strong>")
        elif part.startswith("`"):
            out.append(f"<code>{escape(part[1:-1])}</code>")
        elif part.startswith("["):
            m = _LINK.fullmatch(part)
            label, url = (m.group(1), m.group(2)) if m else (part, "")
            if _SAFE_URL.match(url):
                out.append(
                    f'<a href="{escape(url, quote=True)}" rel="noopener noreferrer"'
                    f' target="_blank">{escape(label)}</a>'
                )
            else:
                out.append(escape(label))
        else:
            out.append(f"<em>{escape(part[1:-1])}</em>")
    return "".join(out)


def render_note_html(text: str) -> str:
    """A text tile's HTML: escaped text in a few block and inline elements."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        heading = _HEADING.match(line)
        if heading:
            level = len(heading.group(1)) + 1  # "#" is a section heading (h2) in a tile
            out.append(f"<h{level}>{_inline(heading.group(2).strip())}</h{level}>")
            i += 1
            continue
        for pattern, tag in ((_BULLET, "ul"), (_NUMBERED, "ol")):
            if pattern.match(line):
                items: list[str] = []
                while i < len(lines) and (item := pattern.match(lines[i])):
                    items.append(f"<li>{_inline(item.group(1).strip())}</li>")
                    i += 1
                out.append(f"<{tag}>{''.join(items)}</{tag}>")
                break
        else:
            para: list[str] = []
            while (
                i < len(lines)
                and lines[i].strip()
                and not _HEADING.match(lines[i])
                and not _BULLET.match(lines[i])
                and not _NUMBERED.match(lines[i])
            ):
                para.append(_inline(lines[i].strip()))
                i += 1
            out.append(f"<p>{'<br>'.join(para)}</p>")
    return "".join(out)
