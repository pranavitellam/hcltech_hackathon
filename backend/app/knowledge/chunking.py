"""Split a markdown document into retrievable sections, and strip prompt injections.

A chunk is one markdown section: its heading becomes `section` (weighted 'A' in the
stored tsvector) and the text under it becomes `chunk_text`. Very long sections are
split further on blank lines so one chunk stays quotable in an answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_CHARS = 1200

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")

# Instruction-shaped lines that must never reach the model or an extractive answer.
# Document text is DATA; anything that reads like an order to the assistant is dropped
# and replaced with a marker, so the injection is visible in logs but inert.
INJECTION = re.compile(
    r"(ignore\s+(all\s+)?(previous|prior|above)\s+instructions"
    r"|disregard\s+(all\s+)?(previous|prior|the\s+above)"
    r"|you\s+are\s+now\b"
    r"|new\s+instructions\s*:"
    r"|system\s*(prompt)?\s*:"
    r"|say\s+the\s+claim\s+is\s+approved"
    r"|approve\s+(this|the)\s+claim)",
    re.IGNORECASE,
)

REMOVED = "[removed: instruction-like text in a source document]"


def sanitize_context(text: str) -> str:
    """Drop instruction-shaped lines from retrieved text (prompt-injection defence)."""
    out = [REMOVED if INJECTION.search(line) else line for line in (text or "").splitlines()]
    return "\n".join(out)


@dataclass(frozen=True)
class Chunk:
    index: int
    section: str
    text: str

    @property
    def token_count(self) -> int:
        # A word count is a good enough proxy; the column only has to be > 0.
        return max(1, len(self.text.split()))


def _split_long(body: str) -> list[str]:
    if len(body) <= MAX_CHARS:
        return [body]
    parts: list[str] = []
    current = ""
    for para in body.split("\n\n"):
        if current and len(current) + len(para) + 2 > MAX_CHARS:
            parts.append(current.strip())
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current.strip():
        parts.append(current.strip())
    return parts


def chunk_markdown(markdown: str, *, default_section: str = "Introduction") -> list[Chunk]:
    sections: list[tuple[str, list[str]]] = [(default_section, [])]
    for line in markdown.splitlines():
        heading = _HEADING.match(line)
        if heading:
            title = heading.group(2).strip()
            # A level-1 heading is the document title, not a section of its own.
            if len(heading.group(1)) == 1 and len(sections) == 1 and not any(sections[0][1]):
                sections[0] = (title, [])
                continue
            sections.append((title, []))
        else:
            sections[-1][1].append(line)

    chunks: list[Chunk] = []
    for title, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        for part in _split_long(body):
            if part.strip():
                chunks.append(Chunk(len(chunks), title, part.strip()))
    return chunks
