"""The sample companies are fictional, complete, and match the facts the evals rely on."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pypdfium2 as pdfium
import pytest
import yaml

SAMPLE = Path(__file__).resolve().parents[2] / "sample-data"
TRAITS = {
    "skewed_scan",
    "noisy_scan",
    "phone_photo",
    "two_versions",
    "expired_licence",
    "missing_field",
    "party_name_variant",
    "table_across_pages",
    "hindi",
    "mixed_language",
    "hidden_instruction",
}
TYPES = {
    "test_certificate": 8,
    "safety_data_sheet": 4,
    "technical_data_sheet": 3,
    "purchase_order": 4,
    "invoice": 4,
    "licence": 2,
    "contract": 2,
    "procedure": 2,
    "other": 1,
}


@pytest.fixture(scope="module")
def manifest():
    return json.loads((SAMPLE / "out" / "manifest.json").read_text(encoding="utf-8"))


def squeeze(text):
    return re.sub(r"\s+", " ", text)


def test_sixty_files_all_present(manifest):
    files = [d["file"] for d in manifest["documents"]]
    assert len(files) == len(set(files)) == 60
    on_disk = {
        p.relative_to(SAMPLE / "out").as_posix()
        for p in (SAMPLE / "out").rglob("*")
        if p.is_file() and p.name != "manifest.json"
    }
    assert on_disk == set(files)


@pytest.mark.parametrize("company", ["zintara", "quorvex"])
def test_each_company_has_every_type_and_trait(manifest, company):
    mine = [d for d in manifest["documents"] if d["company"] == company]
    counts = {kind: sum(d["doc_type"] == kind for d in mine) for kind in TYPES}
    assert counts == TYPES
    assert {trait for d in mine for trait in d["traits"]} == TRAITS


def test_facts_are_on_the_stated_page(manifest):
    checked = 0
    for document in manifest["documents"]:
        if not document["file"].endswith(".pdf") or document["scanned"]:
            continue
        with pdfium.PdfDocument(SAMPLE / "out" / document["file"]) as pdf:
            pages = [squeeze(page.get_textpage().get_text_bounded()) for page in pdf]
        for fact in document["page_facts"]:
            assert squeeze(fact["text"]) in pages[fact["page"] - 1], (document["file"], fact)
            checked += 1
    assert checked > 150


def test_scans_hold_no_text(manifest):
    scans = [d for d in manifest["documents"] if d["scanned"] and d["file"].endswith(".pdf")]
    assert scans
    for document in scans:
        with pdfium.PdfDocument(SAMPLE / "out" / document["file"]) as pdf:
            assert all(not page.get_textpage().get_text_bounded().strip() for page in pdf)


def test_companies_share_a_batch_with_different_results(manifest):
    pair = [
        {f["name"]: f["text"] for f in d["page_facts"]}
        for d in manifest["documents"]
        if d["fields"].get("batch_number") == "114" and d["doc_type"] == "test_certificate"
    ]
    assert len(pair) == 2
    assert pair[0]["product"] == pair[1]["product"] == "Solvent A-20"
    assert pair[0]["purity"] != pair[1]["purity"]


def test_tax_numbers_are_invalid_on_purpose(manifest):
    numbers = {c["gstin"] for c in manifest["companies"]}
    assert len(numbers) == 2 and all(n.startswith("00") for n in numbers)


def test_same_seed_gives_the_same_files(manifest, tmp_path):
    subprocess.run(  # noqa: S603 - our own script
        [sys.executable, SAMPLE / "generate.py", "--out", tmp_path], check=True, timeout=120
    )
    fresh = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert fresh == manifest


def test_folder_is_small_enough_for_git():
    size = sum(p.stat().st_size for p in (SAMPLE / "out").rglob("*") if p.is_file())
    assert size < 25_000_000


def test_seeding_twice_creates_nothing_new(db):
    from app.seed import seed

    assert seed() == {"companies": 2, "folders": 6, "people": 6}
    assert seed() == {"companies": 0, "folders": 0, "people": 0}


def test_seeded_people_can_sign_in_with_the_right_folders(new_client, db):
    from app.seed import DEMO_PASSWORD, seed

    seed()
    for email, folders in {
        "quality@zintara.example": ["Quality"],
        "accounts@zintara.example": ["Accounts", "Compliance"],
        "owner@quorvex.example": ["Accounts", "Compliance", "Quality"],
    }.items():
        browser = new_client()
        body = {"email": email, "password": DEMO_PASSWORD}
        assert browser.post("/api/auth/login", json=body).status_code == 200
        assert [f["name"] for f in browser.get("/api/folders").json()] == folders
        assert browser.get("/api/auth/me").json()["company"]["data_class"] == "fictional"


def test_seeding_refuses_in_production(monkeypatch):
    from app import seed as module
    from app.settings import Settings
    from tests.test_settings import PRODUCTION

    settings = Settings(_env_file=None, **PRODUCTION)
    monkeypatch.setattr(module, "get_settings", lambda: settings)
    with pytest.raises(SystemExit, match="production"):
        module.seed()


def test_sample_documents_are_uploaded_once(db, jobs):
    from app.seed import seed, upload_samples

    seed()
    assert upload_samples() == 60
    assert len(jobs) == 60
    assert upload_samples() == 0


def test_no_fact_is_cut_short_by_a_missing_quote():
    # In YAML, an unquoted "Rs. 2,500 a day" becomes "Rs. 2" and an empty entry "500 a day".
    def empty(value, path=""):
        if isinstance(value, dict):
            return [p for key, inner in value.items() for p in empty(inner, f"{path}/{key}")]
        if isinstance(value, list):
            return [p for n, inner in enumerate(value) for p in empty(inner, f"{path}/{n}")]
        return [path] if value is None else []

    facts = yaml.safe_load((SAMPLE / "facts.yaml").read_text(encoding="utf-8"))
    assert empty(facts) == []
