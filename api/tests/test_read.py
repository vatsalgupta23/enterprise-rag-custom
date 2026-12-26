import io
import time
import zipfile

import docx
import openpyxl
import pypdfium2 as pdfium
import pytest
from PIL import Image
from reportlab.pdfgen import canvas

from app.ingest.read import open_pages, read_page
from app.ingest.sniff import UnreadableFile
from app.providers.gateway import gateway_for
from app.storage import LocalStorage
from tests.conftest import PARTS, SAMPLE, sample_part

QUALITY = SAMPLE / "zintara" / "Quality"


@pytest.fixture
def gateway():
    return gateway_for("fictional")


def pdf(pages, **options):
    out = io.BytesIO()
    page = canvas.Canvas(out, **options)
    for text in pages:
        page.drawString(60, 700, text)
        page.showPage()
    page.save()
    return out.getvalue()


def join(*files):
    whole = pdfium.PdfDocument.new()
    for data in files:
        whole.import_pages(pdfium.PdfDocument(data))
    out = io.BytesIO()
    whole.save(out)
    return out.getvalue()


def read_all(data, kind, gateway):
    return [read_page(page, gateway) for page in open_pages(data, kind)]


def test_mixed_pdf_uses_ai_only_for_scanned_page(gateway):
    mixed = join(
        (QUALITY / "COA-114.pdf").read_bytes(), (QUALITY / "scan_20260611.pdf").read_bytes()
    )
    pages = read_all(mixed, "pdf", gateway)
    assert [p.method for p in pages] == ["direct", "ai"]
    assert [p.number for p in pages] == [1, 2]
    assert all(p.image_png.startswith(b"\x89PNG") for p in pages)


def test_photo_is_read_by_ai(gateway):
    data = (SAMPLE / "zintara/Accounts/IMG_4471.jpg").read_bytes()
    assert [p.method for p in read_all(data, "jpg", gateway)] == ["ai"]


def test_password_pdf():
    from reportlab.lib.pdfencrypt import StandardEncryption

    locked = pdf(["secret"], encrypt=StandardEncryption("open me", strength=128))
    with pytest.raises(UnreadableFile, match="password"):
        list(open_pages(locked, "pdf"))


@pytest.mark.parametrize("data", [b"%PDF-1.7 nothing useful", b"%PDF-1.4\n%%EOF"])
def test_corrupt_pdf(data):
    with pytest.raises(UnreadableFile, match="damaged"):
        list(open_pages(data, "pdf"))


@pytest.mark.parametrize("kind", ["docx", "xlsx", "jpg", "png"])
def test_corrupt_files_of_other_types(kind):
    broken = io.BytesIO()
    with zipfile.ZipFile(broken, "w") as file:
        file.writestr("word/document.xml", "<broken")
        file.writestr("xl/workbook.xml", "<broken")
    data = broken.getvalue() if kind in ("docx", "xlsx") else b"\xff\xd8\xff broken"
    with pytest.raises(UnreadableFile, match="damaged"):
        list(open_pages(data, kind))


def test_101_pages_rejected():
    with pytest.raises(UnreadableFile, match="100 pages"):
        list(open_pages(pdf(["x"] * 101), "pdf"))


def test_zip_bomb_docx_rejected():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("word/document.xml", b"0" * 210_000_000)
    assert len(out.getvalue()) < 1_000_000
    with pytest.raises(UnreadableFile, match="too large"):
        list(open_pages(out.getvalue(), "docx"))


def test_image_with_huge_dimensions_rejected():
    out = io.BytesIO()
    Image.new("1", (20_000, 20_000)).save(out, "PNG")
    assert len(out.getvalue()) < 1_000_000
    with pytest.raises(UnreadableFile, match="too large"):
        list(open_pages(out.getvalue(), "png"))


def test_sideways_photo_is_upright():  # EXIF orientation 6
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    Image.new("RGB", (400, 300), "white").save(out, "JPEG", exif=exif)
    (page,) = open_pages(out.getvalue(), "jpg")
    assert Image.open(io.BytesIO(page.image_png)).size == (300, 400)


def test_large_photo_is_made_smaller():
    out = io.BytesIO()
    Image.new("RGB", (4000, 3000), "white").save(out, "JPEG")
    (page,) = open_pages(out.getvalue(), "jpg")
    assert max(Image.open(io.BytesIO(page.image_png)).size) == 2000


def test_table_survives_as_rows(gateway):
    (page,) = read_all((QUALITY / "COA-114.pdf").read_bytes(), "pdf", gateway)
    lines = page.markdown.splitlines()
    assert "| Purity | GC area | min 99.0 % | 99.2 % |" in lines
    assert page.markdown.count("99.2 %") == 1  # not repeated as loose text
    assert page.markdown.index("CERTIFICATE") < page.markdown.index("| Purity")
    assert page.markdown.index("| Purity") < page.markdown.index("released for dispatch")


def test_docx_keeps_tables_in_place(gateway):
    file = docx.Document()
    file.add_heading("Limits", 1)
    file.add_paragraph("Before")
    table = file.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Purity", "99 | high"
    file.add_paragraph("After")
    out = io.BytesIO()
    file.save(out)
    (page,) = read_all(out.getvalue(), "docx", gateway)
    text = page.markdown
    assert "# Limits" in text
    assert text.index("Before") < text.index("| Purity | 99 / high |") < text.index("After")
    assert page.image_png is None and page.method == "direct"


def test_long_text_is_split_at_paragraphs(gateway):
    paragraphs = [f"Paragraph {n}. " + "word " * 60 for n in range(40)]
    pages = read_all("\n\n".join(paragraphs).encode(), "txt", gateway)
    assert len(pages) > 3
    assert all(len(p.markdown) <= 3300 for p in pages)
    assert all(p.markdown.startswith("Paragraph ") for p in pages)
    assert [p.number for p in pages] == list(range(1, len(pages) + 1))


def test_each_visible_sheet_is_one_page(gateway):
    book = openpyxl.Workbook()
    book.active.title = "Stock"
    book.active.append(["Batch", "Count"])
    book.active.append(["114", 5])
    book.create_sheet("Prices").append(["Rate", 21500.5])
    book.create_sheet("Hidden").append(["secret"])
    book["Hidden"].sheet_state = "hidden"
    book.create_sheet("Empty")
    out = io.BytesIO()
    book.save(out)
    pages = read_all(out.getvalue(), "xlsx", gateway)
    assert [p.number for p in pages] == [1, 2]
    assert "# Stock" in pages[0].markdown and "| 114 | 5 |" in pages[0].markdown
    assert "| Rate | 21500.5 |" in pages[1].markdown


def test_hindi_text_file(gateway):
    (page,) = read_all("सुरक्षा चश्मा पहनें".encode("utf-8-sig"), "txt", gateway)
    assert page.markdown == "सुरक्षा चश्मा पहनें"


@pytest.mark.parametrize("part", range(PARTS))
def test_every_sample_opens_and_shows_its_facts(gateway, part):
    for document in sample_part(part):
        kind = document["file"].rsplit(".", 1)[1]
        pages = open_pages((SAMPLE / document["file"]).read_bytes(), kind)
        texts = {page.number: " ".join((page.text or "").split()) for page in pages}
        if document["scanned"]:
            continue
        for fact in document["page_facts"]:
            wanted = " ".join(fact["text"].split())
            assert wanted in texts[fact["page"]], (document["file"], fact)


def test_storage_round_trip(tmp_path):
    storage = LocalStorage(tmp_path)
    storage.put("a/b/original", b"data")
    assert storage.get("a/b/original") == b"data"
    storage.delete_folder("a/b")
    storage.delete_folder("a/b")  # deleting twice is fine
    with pytest.raises(FileNotFoundError):
        storage.get("a/b/original")


@pytest.mark.parametrize("key", ["../outside", "/etc/passwd", "a/../../b", "", ".", "a/.."])
def test_storage_key_cannot_escape_root(tmp_path, key):
    storage = LocalStorage(tmp_path / "root")
    for action in (lambda: storage.put(key, b"x"), lambda: storage.delete_folder(key)):
        with pytest.raises(ValueError, match="key"):
            action()


def scan_with_footer():
    photo = Image.effect_noise((600, 800), 80).convert("RGB")
    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=(600, 800))
    page.drawInlineImage(photo, 0, 60, 600, 740)
    page.drawString(20, 45, "Digitally signed by A Person, Example Tax Office, 01 Apr 2026")
    page.drawString(20, 30, "Signature valid. Reason: issued to the holder named above.")
    page.showPage()
    page.save()
    return out.getvalue()


def test_signed_scan_is_read_by_ai_and_not_by_its_footer():
    (page,) = open_pages(scan_with_footer(), "pdf")
    assert page.text is None and page.image_png


def test_page_with_a_small_picture_and_text_is_not_sent_to_ai():
    out = io.BytesIO()
    page = canvas.Canvas(out, pagesize=(600, 800))
    page.drawInlineImage(Image.new("RGB", (50, 50), "red"), 20, 700, 100, 60)
    page.drawString(
        60, 600, "A letter with a small logo and enough words to be read directly here."
    )
    page.showPage()
    page.save()
    (found,) = open_pages(out.getvalue(), "pdf")
    assert "enough words" in found.text


def sheet_with(cells):
    book = openpyxl.Workbook()
    for place, value in cells.items():
        book.active[place] = value
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_stray_cell_far_away_does_not_slow_a_sheet_down():
    data = sheet_with({"A1": "Batch", "B1": 114, "XFD1048576": " "})
    start = time.perf_counter()
    (page,) = open_pages(data, "xlsx")
    assert time.perf_counter() - start < 3
    assert "| Batch | 114 |" in page.text


def test_sheet_made_of_empty_cells_is_refused_quickly():
    cells = "".join(f'<row r="{n}"><c r="XFD{n}"><v>1</v></c></row>' for n in range(1, 2000))
    data = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(sheet_with({"A1": 1}))) as old,
        zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as new,
    ):
        for name in old.namelist():
            body = old.read(name)
            if name == "xl/worksheets/sheet1.xml":
                start, _, rest = body.decode().partition("<sheetData>")
                body = f"{start}<sheetData>{cells}</sheetData>{rest.partition('</sheetData>')[2]}"
            new.writestr(name, body)
    with pytest.raises(UnreadableFile, match="too large"):
        list(open_pages(data.getvalue(), "xlsx"))
