import pytest

from app.ingest.chunk import MAX_TOKENS, chunk_document
from app.ingest.classify import DocumentFields, Field
from app.ingest.read import ReadPage, open_pages, read_page
from app.providers.gateway import gateway_for
from app.text import estimate_tokens
from tests.conftest import SAMPLE


def fields(doc_type="other", **values):
    high = {name: Field(value=value, confidence="high") for name, value in values.items()}
    return DocumentFields(doc_type=Field(value=doc_type, confidence="high"), **high)


def pages(*texts):
    return [ReadPage(n, text, "direct", None) for n, text in enumerate(texts, 1)]


def sample(path):
    gateway = gateway_for("fictional")
    raw = open_pages((SAMPLE / path).read_bytes(), path.rsplit(".", 1)[1])
    return [read_page(page, gateway) for page in raw]


def table(rows, start=1):
    lines = ["| Drum | Purity |", "| --- | --- |"]
    return "\n".join(lines + [f"| Drum {n} | 99.{n % 10} % |" for n in range(start, start + rows)])


def test_certificate_table_and_header_stay_together():
    chunks = chunk_document(
        "COA-114.pdf", fields("test_certificate"), sample("zintara/Quality/COA-114.pdf")
    )
    assert len(chunks) == 1
    assert "Date of issue 14 Mar 2026" in chunks[0].text
    assert "| Purity | GC area | min 99.0 % | 99.2 % |" in chunks[0].text


def test_table_too_large_for_one_chunk_repeats_headings():
    chunks = chunk_document("a", fields("test_certificate"), pages("Intro\n\n" + table(500)))
    assert len(chunks) > 1
    assert all(c.text.count("| Drum | Purity |") == 1 for c in chunks if "| Drum " in c.text)
    everything = "\n".join(chunk.text for chunk in chunks)
    assert all(everything.count(f"| Drum {n} |") == 1 for n in range(1, 501))


def test_table_across_two_pages_is_one_chunk_with_both_pages():
    first = "Results\n\n" + table(10) + "\n\nSample. Page 1"
    second = table(10, start=11) + "\n\nEnd"
    found = [
        c
        for c in chunk_document("a", fields("test_certificate"), pages(first, second))
        if "| Drum 5 |" in c.text
    ]
    assert len(found) == 1
    assert (found[0].page_from, found[0].page_to) == (1, 2)
    assert "| Drum 15 |" in found[0].text
    assert found[0].text.count("| Drum | Purity |") == 1


def test_different_tables_on_two_pages_are_not_joined():
    other = "| Name | Price |\n| --- | --- |\n| A | 5 |"
    chunks = chunk_document("a", fields("invoice"), pages(table(3), other))
    assert [(c.page_from, c.page_to) for c in chunks] == [(1, 1), (2, 2)]


def test_table_with_only_headings_keeps_its_page():
    lone = "| Name | Price |\n| --- | --- |"
    chunks = chunk_document("a", fields("invoice"), pages("Intro", lone))
    assert [(c.page_from, c.page_to) for c in chunks] == [(1, 1), (2, 2)]


def test_real_certificate_across_pages():
    chunks = chunk_document(
        "COA-142", fields("test_certificate"), sample("zintara/Quality/COA-142-drumwise.pdf")
    )
    odd = [c for c in chunks if "| Drum 37 | 98.8 % |" in c.text]
    assert len(odd) == 1 and odd[0].page_from <= 2 <= odd[0].page_to
    assert "| Drum | Purity | Moisture | Remark |" in odd[0].text


def test_safety_sheet_splits_at_numbered_sections():
    chunks = chunk_document(
        "SDS", fields("safety_data_sheet"), sample("zintara/Quality/SDS-Solvent-A20.pdf")
    )
    assert len(chunks) >= 4
    bodies = [c.text.split("\n\n", 1)[1] for c in chunks]
    assert all(body.split(".")[0].isdigit() for body in bodies[1:])  # each starts at a section
    holding = [c for c in chunks if "nitrile gloves of 0.4 mm" in c.text]
    assert len(holding) == 1 and "8. Protection" in holding[0].text


def test_section_running_over_a_page_keeps_both_pages():
    long = "Rule. " * 100
    chunks = chunk_document("a", fields("contract"), pages(f"1. One\n{long}", f"{long}\n2. Two\nx"))
    assert (chunks[0].page_from, chunks[0].page_to) == (1, 2)
    assert chunks[1].page_from == chunks[1].page_to == 2


def test_spreadsheet_chunks_repeat_column_headings():
    rows = [f"| Solvent A-20 | {n} | {n * 3} |" for n in range(400)]
    text = "\n".join(["# Stock", "", "| Zintara |", "| Product | Batch | Count |", *rows])
    chunks = chunk_document("a", fields("other"), pages(text))
    assert len(chunks) > 1
    assert all(c.text.count("| Product | Batch | Count |") == 1 for c in chunks)
    assert all("# Stock" in c.text for c in chunks)


def test_every_chunk_starts_with_what_the_document_is():
    known = fields(
        "safety_data_sheet", party="Brightcoat", product="Solvent A-20", batch_number="114"
    )
    for chunk in chunk_document("SDS.pdf", known, sample("zintara/Quality/SDS-Solvent-A20.pdf")):
        start = chunk.text.split("\n\n", 1)[0]
        for part in ("SDS.pdf", "Safety data sheet", "Brightcoat", "Solvent A-20", "114"):
            assert part in start


def test_uncertain_values_are_left_out_of_the_start():
    unsure = DocumentFields(
        doc_type=Field(value="invoice", confidence="low"),
        party=Field(value="Wrong Guess Ltd", confidence="low"),
    )
    (chunk,) = chunk_document("a.pdf", unsure, pages("Some text"))
    assert "Wrong Guess" not in chunk.text and "Invoice" not in chunk.text


def test_plain_text_has_small_overlap():
    paragraphs = [f"Paragraph {n}. " + "word " * 40 for n in range(30)]
    chunks = chunk_document("a", fields("other"), pages("\n\n".join(paragraphs)))
    assert len(chunks) > 2
    first, second = (c.text for c in chunks[:2])
    shared = [p.strip() for p in paragraphs if p.strip() in first and p.strip() in second]
    assert len(shared) == 1


@pytest.mark.parametrize("doc_type", ["other", "test_certificate", "contract", "invoice"])
@pytest.mark.parametrize("text", ["x" * 60_000, "शब्द " * 6000, table(900)])
def test_no_chunk_is_too_long(doc_type, text):
    chunks = chunk_document("a" * 200, fields(doc_type), pages(text))
    assert chunks
    assert all(estimate_tokens(c.text) <= MAX_TOKENS for c in chunks)


def test_empty_document_gives_no_chunks():
    assert chunk_document("a", fields(), pages("", "  \n ")) == []
    assert chunk_document("a", fields(), []) == []
