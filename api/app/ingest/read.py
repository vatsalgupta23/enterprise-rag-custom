"""Turns a file into numbered pages of text.

Pages are read one at a time, so a long scan never sits in memory all at once.
"""

import io
import zipfile
from collections.abc import Container, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

import docx
import openpyxl
import pdfplumber
import pypdfium2 as pdfium
from docx.document import Document
from docx.table import Table
from PIL import Image, ImageOps

from app.ingest.sniff import FileKind, UnreadableFile
from app.providers.gateway import AiGateway

MAX_PAGES = 100
MIN_DIRECT_CHARACTERS = 50
# A picture over most of the page with only this much text is a scan with a stamp or signature.
SCAN_COVERS, FEW_CHARACTERS = 0.5, 600
PART_CHARACTERS = 3000
MAX_UNPACKED_BYTES = 200_000_000
MAX_SHEET_CHARACTERS = 1_000_000
MAX_SHEET_CELLS = 5_000_000
MAX_PIXELS = 80_000_000
MAX_SIDE = 2000
DPI = 150

DAMAGED = "This file is damaged and can't be opened."
TOO_LARGE = "This file is too large once opened."


@dataclass(frozen=True)
class RawPage:
    """`text` is None when only a picture of the page exists and AI has to read it."""

    number: int
    text: str | None
    image_png: bytes | None


@dataclass(frozen=True)
class ReadPage:
    number: int
    markdown: str
    method: Literal["direct", "ai"]
    image_png: bytes | None


def open_pages(data: bytes, kind: FileKind, skip: Container[int] = ()) -> Iterator[RawPage]:
    """Yields the file's pages in order, leaving out the page numbers in `skip`."""
    match kind:
        case "pdf":
            yield from _pdf(data, skip)
        case "jpg" | "png":
            yield from (p for p in [_picture(data)] if p.number not in skip)
        case "docx":
            yield from _parts(_docx_blocks(data), skip)
        case "xlsx":
            yield from (page for page in _xlsx(data) if page.number not in skip)
        case "txt":
            text = data.decode("utf-8-sig").replace("\r\n", "\n")
            yield from _parts((block.strip() for block in text.split("\n\n")), skip)


def read_page(raw: RawPage, gateway: AiGateway) -> ReadPage:
    if raw.text is not None:
        return ReadPage(raw.number, raw.text, "direct", raw.image_png)
    if raw.image_png is None:
        raise ValueError("A page needs text or an image")
    page, _ = gateway.language.read_page(raw.image_png, "image/png")
    return ReadPage(raw.number, page.markdown.strip(), "ai", raw.image_png)


@contextmanager
def _damaged_unless_read() -> Iterator[None]:
    """File libraries fail in many ways on bad input. All of them mean the same to a person."""
    try:
        yield
    except (UnreadableFile, MemoryError):
        raise
    except Image.DecompressionBombError:
        raise UnreadableFile(TOO_LARGE) from None
    except Exception:
        raise UnreadableFile(DAMAGED) from None


def _too_many() -> UnreadableFile:
    return UnreadableFile(f"This file has more than {MAX_PAGES} pages. Split it and try again.")


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG", optimize=False)
    return out.getvalue()


# --- PDF ---------------------------------------------------------------------------------------


def _pdf(data: bytes, skip: Container[int]) -> Iterator[RawPage]:
    try:
        file = pdfium.PdfDocument(data)
        count = len(file)
    except pdfium.PdfiumError as error:
        if "password" in str(error).lower():
            message = "This PDF needs a password. Save a copy without one and upload that."
            raise UnreadableFile(message) from None
        raise UnreadableFile(DAMAGED) from None
    try:
        if count == 0:
            raise UnreadableFile(DAMAGED)
        if count > MAX_PAGES:
            raise _too_many()
        for index in range(count):
            if index + 1 not in skip:
                with _damaged_unless_read():
                    page = _pdf_page(file, data, index)
                yield page
    finally:
        file.close()


def _pdf_page(file: pdfium.PdfDocument, data: bytes, index: int) -> RawPage:
    page = file[index]
    try:
        longest = max(page.get_size())
        # A page can claim to be metres wide, so its picture is limited in size.
        image = page.render(scale=min(DPI / 72, 2 * MAX_SIDE / longest)).to_pil()
        text = page.get_textpage().get_text_bounded()
        covered = _picture_share(page)
    finally:
        page.close()
    characters = sum(not character.isspace() for character in text)
    is_scan = covered >= SCAN_COVERS and characters < FEW_CHARACTERS
    direct = characters >= MIN_DIRECT_CHARACTERS and not is_scan
    if direct:
        text = _pdf_layout(data, index) or text
    elif _is_blank(image):
        text, direct = "", True
    return RawPage(index + 1, text.strip() if direct else None, _png(image))


def _picture_share(page: pdfium.PdfPage) -> float:
    """How much of the page its largest picture covers, from 0 to 1."""
    width, height = page.get_size()
    largest = 0.0
    for picture in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = picture.get_bounds()
        across = min(right, width) - max(left, 0)
        up = min(top, height) - max(bottom, 0)
        largest = max(largest, max(across, 0) * max(up, 0))
    return float(largest / (width * height))


def _is_blank(image: Image.Image) -> bool:
    low, high = image.convert("L").getextrema()
    return int(high) - int(low) < 10  # type: ignore[arg-type]


def _pdf_layout(data: bytes, index: int) -> str | None:
    """The page's text with ruled tables kept as rows, or None if the layout can't be read."""
    try:
        with pdfplumber.open(io.BytesIO(data), pages=[index + 1]) as pdf:
            page = pdf.pages[0]
            tables = page.find_tables()
            boxes = [table.bbox for table in tables]

            def outside(item: dict[str, Any]) -> bool:
                x, y = (item["x0"] + item["x1"]) / 2, (item["top"] + item["bottom"]) / 2
                return not any(a <= x <= c and b <= y <= d for a, b, c, d in boxes)

            loose = page.filter(lambda item: item["object_type"] != "char" or outside(item))
            pieces = [(line["top"], line["text"]) for line in loose.extract_text_lines()]
            pieces += [(table.bbox[1], "\n" + _rows(table.extract()) + "\n") for table in tables]
    except Exception:
        return None  # the plain text is still good enough to search
    return "\n".join(text for _, text in sorted(pieces, key=lambda piece: piece[0]))


# --- Pictures ----------------------------------------------------------------------------------


def _picture(data: bytes) -> RawPage:
    with _damaged_unless_read(), Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > MAX_PIXELS:
            raise UnreadableFile(TOO_LARGE)
        upright = ImageOps.exif_transpose(image).convert("RGB")
        upright.thumbnail((MAX_SIDE, MAX_SIDE))
        return RawPage(1, None, _png(upright))


# --- Word, Excel and text ----------------------------------------------------------------------


def _rows(rows: Iterable[Iterable[Any]]) -> str:
    """Markdown table rows. The second line marks the first row as headings."""
    lines = ["| " + " | ".join(_cell(value) for value in row) + " |" for row in rows]
    if len(lines) > 1:
        lines.insert(1, "|" + " --- |" * (lines[0].count(" | ") + 1))
    return "\n".join(lines)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    return " ".join(str(value).split()).replace("|", "/")


def _check_unpacked(data: bytes) -> None:
    """Office files are zip files. A tiny one can unpack to fill the memory."""
    with zipfile.ZipFile(io.BytesIO(data)) as file:
        if sum(item.file_size for item in file.infolist()) > MAX_UNPACKED_BYTES:
            raise UnreadableFile(TOO_LARGE)


def _docx_blocks(data: bytes) -> list[str]:
    with _damaged_unless_read():
        _check_unpacked(data)
        return list(_blocks(docx.Document(io.BytesIO(data))))


def _blocks(document: Document) -> Iterator[str]:
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            yield _rows([cell.text for cell in row.cells] for row in item.rows)
            continue
        text = item.text.strip()
        style = (item.style.name or "") if item.style else ""
        if text and style.startswith("Heading "):
            text = "#" * min(6, int(style.split()[1])) + " " + text
        if text:
            yield text


def _xlsx(data: bytes) -> Iterator[RawPage]:
    pages: list[RawPage] = []
    with _damaged_unless_read():
        _check_unpacked(data)
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        used = visited = 0
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            rows = []
            # Otherwise one stray cell makes every row as wide as the sheet's furthest column.
            sheet.reset_dimensions()
            for row in sheet.iter_rows(values_only=True):
                values = list(row)
                while values and values[-1] is None:
                    values.pop()
                if values:
                    rows.append(values)
                    used += sum(len(str(value)) for value in values if value is not None)
                visited += 1 + len(row)
                if used > MAX_SHEET_CHARACTERS or visited > MAX_SHEET_CELLS:
                    raise UnreadableFile(TOO_LARGE)
            if rows:
                text = f"# {sheet.title}\n\n" + "\n".join(_rows([row]) for row in rows)
                pages.append(RawPage(len(pages) + 1, text, None))
        book.close()
    if len(pages) > MAX_PAGES:
        raise _too_many()
    yield from pages


def _parts(blocks: Iterable[str], skip: Container[int]) -> Iterator[RawPage]:
    """Groups blocks into parts of about 3,000 characters, since these files have no pages."""
    parts: list[str] = []
    current = ""
    for block in blocks:
        for piece in _pieces(block):
            if current and len(current) + len(piece) > PART_CHARACTERS:
                parts.append(current)
                current = ""
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        parts.append(current)
    if len(parts) > MAX_PAGES:
        raise _too_many()
    for number, text in enumerate(parts, 1):
        if number not in skip:
            yield RawPage(number, text, None)


def _pieces(block: str) -> Iterator[str]:
    """Cuts a block that is too long on its own at a line end, a space, or as a last resort."""
    while len(block) > PART_CHARACTERS:
        cut = max(block.rfind("\n", 1, PART_CHARACTERS), block.rfind(" ", 2000, PART_CHARACTERS))
        cut = cut if cut > 0 else PART_CHARACTERS
        yield block[:cut].rstrip()
        block = block[cut:].lstrip()
    if block:
        yield block
