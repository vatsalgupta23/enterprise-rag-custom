"""Splits a document into passages for searching, in the way that suits its type."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from app.ingest.classify import DocumentFields
from app.ingest.read import ReadPage
from app.text import estimate_tokens

MAX_TOKENS = 1500
PARAGRAPH_TOKENS = 500
SECTION_TOKENS = 120
OVERLAP_TOKENS = 100

TABLE_TYPES = {"test_certificate", "invoice", "purchase_order"}
SECTION_TYPES = {"safety_data_sheet", "procedure", "contract"}

TABLE_LINE = re.compile(r"^\|.*\|$")
RULE_LINE = re.compile(r"^\|(?:\s*:?-+:?\s*\|)+$")
SECTION_LINE = re.compile(r"^(?:#+\s*)?(?:section\s+)?\d{1,2}[.)]\s*\D", re.IGNORECASE)


@dataclass(frozen=True)
class ChunkDraft:
    page_from: int
    page_to: int
    text: str


@dataclass(frozen=True)
class _Piece:
    text: str
    page_from: int
    page_to: int


@dataclass
class _Table:
    page: int
    heading: list[str]
    rows: list[tuple[int, str]] = field(default_factory=list)


@dataclass(frozen=True)
class _Text:
    page: int
    text: str


def chunk_document(title: str, fields: DocumentFields, pages: list[ReadPage]) -> list[ChunkDraft]:
    start = _start(title, fields)
    room = MAX_TOKENS - estimate_tokens(start) - 5
    kept = [page for page in pages if page.markdown.strip()]
    if any(_is_sheet(page) for page in kept):
        bodies = [piece for page in kept for piece in _sheet(page, room)]
    elif fields.doc_type.value in TABLE_TYPES:
        bodies = _with_tables(kept, room)
    elif fields.doc_type.value in SECTION_TYPES:
        bodies = _sections(kept, room)
    else:
        bodies = _paragraphs(kept, room)
    return [ChunkDraft(b.page_from, b.page_to, f"{start}\n\n{b.text}") for b in bodies]


def _start(title: str, fields: DocumentFields) -> str:
    """What the document is, on every passage. Uncertain values are left out, not repeated."""
    details = []
    if fields.doc_type.confidence == "high" and fields.doc_type.value != "other":
        details.append((fields.doc_type.value or "").replace("_", " ").capitalize())
    for name, known in (
        ("Party", fields.party),
        ("Product", fields.product),
        ("Batch", fields.batch_number),
        ("Number", fields.document_number),
        ("Date", fields.issue_date),
    ):
        if known.value and known.confidence == "high":
            details.append(f"{name}: {known.value[:120]}")
    return "\n".join([f"[{title[:200]}]", *([" | ".join(details)] if details else [])])


# --- Shared pieces -----------------------------------------------------------------------------


def _split(text: str, room: int) -> Iterator[str]:
    """Cuts text to fit, at a line end or space where there is one."""
    while estimate_tokens(text) > room:
        size = len(text)
        while estimate_tokens(text[:size]) > room:
            size = size * 3 // 4
        cut = max(text.rfind("\n", 1, size), text.rfind(" ", 1, size))
        cut = cut if cut > size // 2 else size
        yield text[:cut].strip()
        text = text[cut:].strip()
    if text:
        yield text


def _pack(pieces: list[_Piece], room: int, enough: int, overlap: int = 0) -> list[_Piece]:
    """Joins neighbours until there is `enough`, never going over `room`."""
    packed: list[_Piece] = []
    current: list[_Piece] = []

    def close() -> None:
        if current:
            text = "\n\n".join(piece.text for piece in current)
            packed.append(_Piece(text, current[0].page_from, current[-1].page_to))

    def size(parts: list[_Piece]) -> int:
        return sum(estimate_tokens(part.text) + 1 for part in parts)

    fresh = False  # whether `current` holds anything not already in the last passage
    for piece in pieces:
        if current and (size([*current, piece]) > room or size(current) >= enough):
            close()
            last = current[-1]
            keep = estimate_tokens(last.text) <= overlap and size([last, piece]) <= room
            current = [last] if keep else []
        current.append(piece)
        fresh = True
    if fresh:
        close()
    return packed


def _table_pieces(heading: list[str], rows: list[tuple[int, str]], room: int) -> list[_Piece]:
    """A table as one piece if it fits, or several that each repeat the headings."""
    top = "\n".join(heading)
    space = room - estimate_tokens(top) - 2
    if space < room // 3:  # headings too long to repeat
        rows = [*((rows[0][0] if rows else 1, line) for line in heading), *rows]
        top, space = "", room
    pieces: list[_Piece] = []
    lines: list[tuple[int, str]] = []

    def close() -> None:
        body = "\n".join(line for _, line in lines)
        text = f"{top}\n{body}" if top and body else top or body
        pieces.append(_Piece(text, lines[0][0], lines[-1][0]))

    for page, row in rows:
        for part in _split(row, space):
            if lines and estimate_tokens("\n".join([*(x for _, x in lines), part])) > space:
                close()
                lines = []
            lines.append((page, part))
    if lines:
        close()
    return pieces


# --- Certificates, invoices and orders ---------------------------------------------------------


def _blocks(pages: list[ReadPage]) -> list[_Text | _Table]:
    """Text and tables in order. A table that carries on over a page is joined back together."""
    blocks: list[_Text | _Table] = []
    for page in pages:
        first_on_page = True
        for part in _runs(page.markdown):
            if not TABLE_LINE.match(part[0]):
                blocks.append(_Text(page.number, "\n".join(part)))
                continue
            has_heading = len(part) > 1 and bool(RULE_LINE.match(part[1]))
            heading = part[:2] if has_heading else []
            rows = [(page.number, line) for line in part[len(heading) :]]
            earlier = _open_table(blocks, page.number) if first_on_page else None
            if earlier and (not heading or heading[0] == earlier.heading[0]):
                earlier.rows += rows
            else:
                blocks.append(_Table(page.number, heading or [rows.pop(0)[1]], rows))
            first_on_page = False
    return blocks


def _runs(text: str) -> Iterator[list[str]]:
    """Groups of neighbouring lines that are all table rows or all ordinary text."""
    run: list[str] = []
    for line in (line.strip() for line in text.splitlines()):
        if not line:
            continue
        if run and bool(TABLE_LINE.match(line)) != bool(TABLE_LINE.match(run[-1])):
            yield run
            run = []
        run.append(line)
    if run:
        yield run


def _open_table(blocks: list[_Text | _Table], page: int) -> _Table | None:
    """The table the last page ended with, looking past a short footer."""
    for block in reversed(blocks):
        if isinstance(block, _Table):
            return block if block.rows and block.rows[-1][0] == page - 1 else None
        if len(block.text) > 200:
            return None
    return None


def _with_tables(pages: list[ReadPage], room: int) -> list[_Piece]:
    """Keeps a page's text and tables together, and a long table separate."""
    packed: list[_Piece] = []
    group: list[_Piece] = []
    for block in _blocks(pages):
        if isinstance(block, _Table):
            if block.rows:
                pieces = _table_pieces(block.heading, block.rows, room)
            else:
                pieces = [_Piece("\n".join(block.heading), block.page, block.page)]
        else:
            pieces = [_Piece(part, block.page, block.page) for part in _split(block.text, room)]
        for piece in pieces:
            if group and (group[-1].page_to, piece.page_to) != (piece.page_from, piece.page_from):
                packed += _pack(group, room, room)
                group = []
            group.append(piece)
    return packed + _pack(group, room, room)


# --- Safety sheets, procedures and contracts ---------------------------------------------------


def _sections(pages: list[ReadPage], room: int) -> list[_Piece]:
    sections: list[list[tuple[int, str]]] = [[]]
    for page in pages:
        for line in page.markdown.splitlines():
            if SECTION_LINE.match(line.strip()) and sections[-1]:
                sections.append([])
            if line.strip():
                sections[-1].append((page.number, line.strip()))
    pieces = [
        piece for section in sections if section for piece in _table_pieces([], section, room)
    ]
    return _pack(pieces, room, SECTION_TOKENS)


# --- Spreadsheets ------------------------------------------------------------------------------


def _is_sheet(page: ReadPage) -> bool:
    lines = [line for line in page.markdown.splitlines() if line.strip()]
    return (
        len(lines) > 1
        and lines[0].startswith("# ")
        and all(TABLE_LINE.match(line) for line in lines[1:])
        and not any(RULE_LINE.match(line) for line in lines)
    )


def _sheet(page: ReadPage, room: int) -> list[_Piece]:
    name, *lines = [line for line in page.markdown.splitlines() if line.strip()]
    widest = max(line.count(" | ") for line in lines)
    at = next(i for i, line in enumerate(lines) if line.count(" | ") == widest)
    above, heading, rows = lines[:at], lines[at], lines[at + 1 :]
    whole = "\n".join([name, *lines])
    if estimate_tokens(whole) <= room:
        return [_Piece(whole, page.number, page.number)]
    pieces = _table_pieces([name, heading], [(page.number, row) for row in rows], room)
    if above:
        pieces = [
            *_table_pieces([name, heading], [(page.number, row) for row in above], room),
            *pieces,
        ]
    return pieces


# --- Everything else ---------------------------------------------------------------------------


def _paragraphs(pages: list[ReadPage], room: int) -> list[_Piece]:
    pieces = [
        _Piece(part, page.number, page.number)
        for page in pages
        for block in re.split(r"\n\s*\n", page.markdown)
        if block.strip()
        for part in _split(block.strip(), min(room, PARAGRAPH_TOKENS))
    ]
    return _pack(pieces, room, PARAGRAPH_TOKENS, OVERLAP_TOKENS)
