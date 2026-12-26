import pytest

from app.ingest.classify import Extraction, classify, normalise_code, parse_date, short_code
from app.ingest.read import ReadPage, open_pages, read_page
from app.providers.base import Usage
from app.providers.fakes import FakeEmbedder
from app.providers.gateway import AiGateway, gateway_for
from tests.conftest import PARTS, SAMPLE, sample_part

TEXT = """Certificate no. ZDC/COA/0114
Batch no. 114
Customer Brightcoat Example Paints
Date of issue 14 Mar 2026
Retest date 03/04/2027"""


class Scripted:
    model_id = "scripted"
    safe_for_private_data = True

    def __init__(self, **reply):
        self.reply = reply
        self.sent = ""

    def generate_json(self, system, user, schema):
        self.sent = user
        return schema(**self.reply), Usage("scripted", 0, 0)


def run(text=TEXT, **reply):
    model = Scripted(**reply)
    pages = [ReadPage(1, text, "direct", None)]
    return classify(pages, "a.pdf", AiGateway("fictional", model, FakeEmbedder(), None)), model


@pytest.mark.parametrize(
    ("written", "code"),
    [
        ("114", "114"),
        ("B-114", "114"),
        ("Batch No. 114", "114"),
        ("batch 114", "114"),
        ("LOT NO: 114", "114"),
        ("b - 114", "114"),
        ("बैच ११४", "114"),
        ("ZDC/COA/0114", "ZDCCOA0114"),
        ("BEP/PO/2291", "BEPPO2291"),
        ("Batchelor-7", "BATCHELOR7"),
        ("", ""),
        ("batch no.", ""),
    ],
)
def test_normalise_code(written, code):
    assert normalise_code(written) == code


@pytest.mark.parametrize(
    ("written", "short"),
    [
        ("ZDC/26/0311", "311"),
        ("BEP/PO/2291", "2291"),
        ("ZDC/COA/0127-R1", "127"),
        ("ZDC/AGR/2026/03", ""),
        ("QSP-WI-04", ""),
        ("Solvent A-20", ""),
    ],
)
def test_short_code(written, short):
    assert short_code(written) == short


@pytest.mark.parametrize(
    ("printed", "iso", "certain"),
    [
        ("14 Mar 2026", "2026-03-14", True),
        ("14 March, 2026", "2026-03-14", True),
        ("March 14, 2026", "2026-03-14", True),
        ("2026-03-14", "2026-03-14", True),
        ("14/03/2026", "2026-03-14", True),
        ("14-03-26", "2026-03-14", True),
        ("05.05.2026", "2026-05-05", True),
        ("03/04/2026", "2026-04-03", False),
        ("03/14/2026", "2026-03-14", False),
    ],
)
def test_dates(printed, iso, certain):
    assert parse_date(printed) == (iso, certain)


@pytest.mark.parametrize("printed", ["", "soon", "31/02/2026", "2026"])
def test_not_a_date(printed):
    assert parse_date(printed) is None


def test_values_found_in_the_text_are_high_confidence():
    fields, _ = run(
        doc_type="test_certificate",
        doc_type_certain=True,
        party="brightcoat  example paints",
        batch_number="114",
        issue_date="14 Mar 2026",
    )
    assert fields.doc_type.confidence == "high"
    assert (fields.party.value, fields.party.confidence) == ("brightcoat example paints", "high")
    assert (fields.issue_date.value, fields.issue_date.confidence) == ("2026-03-14", "high")


def test_invented_value_is_low_confidence():
    fields, _ = run(batch_number="999", party="Someone Else Ltd", issue_date="15 Mar 2026")
    assert fields.batch_number.confidence == "low"
    assert fields.party.confidence == "low"
    assert fields.issue_date.confidence == "low"


def test_part_of_a_longer_number_does_not_count_as_found():
    fields, _ = run(text="Batch no. 1145", batch_number="114")
    assert fields.batch_number.confidence == "low"


def test_ambiguous_date_is_day_first_and_low():
    fields, _ = run(expiry_date="03/04/2027")
    assert (fields.expiry_date.value, fields.expiry_date.confidence) == ("2027-04-03", "low")


def test_missing_values_stay_empty():
    fields, _ = run(party="", product=None, issue_date="not given")
    assert fields.party.value is fields.product.value is fields.issue_date.value is None


def test_long_documents_are_shortened_but_keep_the_end():
    _, model = run(text="start " + "x" * 100_000 + " end")
    assert len(model.sent) < 20_000
    assert "start" in model.sent and "end" in model.sent


def test_no_text_means_no_ai_call():
    fields, model = run(text="  ")
    assert model.sent == ""
    assert (fields.doc_type.value, fields.doc_type.confidence) == ("other", "low")


def test_only_known_types_are_accepted():
    with pytest.raises(ValueError):
        Extraction(doc_type="recipe")


@pytest.mark.parametrize("part", range(PARTS))
def test_fake_model_sorts_the_sample_documents(part):
    """Browser tests and the free CI evals rely on this."""
    gateway = gateway_for("fictional")
    for document in sample_part(part):
        if document["scanned"] or document["doc_type"] == "other":
            continue
        kind = document["file"].rsplit(".", 1)[1]
        raw = open_pages((SAMPLE / document["file"]).read_bytes(), kind)
        fields = classify([read_page(p, gateway) for p in raw], document["file"], gateway)
        assert fields.doc_type.value == document["doc_type"], document["file"]
        assert fields.batch_number.value == document["fields"]["batch_number"], document["file"]
        assert fields.document_number.value == document["fields"]["document_number"]
