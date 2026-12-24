import pytest
from psycopg.types.json import Jsonb

from app.access import load_access
from app.providers.base import ProviderRateLimited, ProviderUnavailable
from app.providers.fakes import FakeEmbedder, FakeLanguageModel, FakeReranker
from app.providers.gateway import AiGateway
from app.search.query_plan import plan_query
from app.search.service import search

MODES = ["keyword", "meaning", "hybrid", "hybrid_rerank"]


class Counting:
    """The usual stand-ins, not cleared for private data, counting calls and failing on demand."""

    def __init__(self):
        self.calls = 0
        self.embed_error = self.rerank_error = None
        outer = self

        class Embedder(FakeEmbedder):
            safe_for_private_data = False

            def embed(self, texts, kind):
                outer.calls += 1
                if outer.embed_error:
                    raise outer.embed_error
                return super().embed(texts, kind)

        class Reranker(FakeReranker):
            safe_for_private_data = False

            def rerank(self, query, passages, top_k):
                outer.calls += 1
                outer.passages = list(passages)
                if outer.rerank_error:
                    raise outer.rerank_error
                return super().rerank(query, passages, top_k)

        self.embedder, self.reranker = Embedder(), Reranker()

    def gateway(self, data_class="fictional", reranker=True):
        return AiGateway(
            data_class, FakeLanguageModel(), self.embedder, self.reranker if reranker else None
        )


@pytest.fixture
def ai():
    return Counting()


@pytest.fixture
def add(make_document, make_chunk, insert):
    """Adds a ready document with its passages, as processing would leave it."""

    def run(folder, title, *texts, model="fake-embedder", certain=True, **known):
        fields = {
            "doc_type": {
                "value": known.get("doc_type"),
                "confidence": "high" if certain else "low",
            },
            "issue_date": {"value": known.get("issued"), "confidence": "high"},
        }
        document = make_document(
            folder,
            title,
            doc_type=known.get("doc_type"),
            codes=known.get("codes", []),
            fields=Jsonb(fields),
        )
        for position, text in enumerate(texts):
            chunk = make_chunk(folder, document, text, page=position + 1, position=position)
            vector = FakeEmbedder().embed([text], "document")[0]
            insert(
                folder.company, "chunk_embedding", company_id=folder.company.id, chunk_id=chunk.id,
                model=model, embedding=str(vector),
            )  # fmt: skip
        return document

    return run


@pytest.fixture
def company(make_company):
    return make_company()


@pytest.fixture
def folder(company, make_folder):
    return make_folder(company)


@pytest.fixture
def owner(company, folder, make_user):
    return load_access(company.id, make_user(company).id)


def find(access, question, gateway, mode="hybrid_rerank"):
    return search(access, plan_query(question, [], gateway), mode, gateway)


def titles(result):
    return [hit.title for hit in result.hits]


@pytest.fixture
def certificates(add, folder):
    for batch in range(100, 130):
        add(
            folder,
            f"COA-{batch}.pdf",
            f"Test certificate Batch no. {batch} Purity 99.{batch % 10} %",
            codes=[str(batch), f"ZDCCOA0{batch}"],
            doc_type="test_certificate",
        )
    add(folder, "Stock.xlsx", "Batch 114 114 114 test certificate count", doc_type="other")


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    "q", ["114", "B-114", "Batch No. 114", "batch 114 ka test certificate", "ZDC/COA/0114"]
)
def test_batch_formats_find_certificate(owner, certificates, ai, q, mode):
    result = find(owner, q, ai.gateway(), mode)
    assert titles(result)[0] == "COA-114.pdf"
    assert len(result.hits) <= 8
    assert result.notices == []


@pytest.mark.parametrize("mode", MODES)
def test_same_batch_in_other_company_never_appears(
    owner, folder, add, ai, make_company, make_folder, mode
):
    theirs = make_folder(make_company("Other"))
    add(theirs, "theirs.pdf", "Batch 114 purity", codes=["114"], doc_type="test_certificate")
    add(folder, "ours.pdf", "Batch 114 purity", codes=["114"], doc_type="test_certificate")
    assert titles(find(owner, "batch 114 purity", ai.gateway(), mode)) == ["ours.pdf"]


@pytest.mark.parametrize("mode", MODES)
def test_folder_limit_applies_in_every_mode(company, folder, add, ai, make_folder, make_user, mode):
    accounts = make_folder(company, "Accounts")
    add(accounts, "secret.pdf", "Batch 114 price", codes=["114"])
    add(folder, "open.pdf", "Batch 114 purity", codes=["114"])
    staff = load_access(company.id, make_user(company, "staff", [folder]).id)
    assert titles(find(staff, "batch 114 price", ai.gateway(), mode)) == ["open.pdf"]


def test_named_type_excludes_only_confidently_different_types(owner, folder, add, ai):
    add(folder, "invoice.pdf", "solvent price", doc_type="invoice")
    add(folder, "order.pdf", "solvent price", doc_type="purchase_order")
    add(folder, "unsure.pdf", "solvent price", doc_type="purchase_order", certain=False)
    found = titles(find(owner, "invoice for solvent price", ai.gateway()))
    assert set(found) == {"invoice.pdf", "unsure.pdf"}


def test_wrongly_sorted_document_found_by_exact_code(owner, folder, add, ai):
    add(folder, "wrong.pdf", "Batch no. 114 purity", codes=["114"], doc_type="invoice")
    add(folder, "other.pdf", "purity", doc_type="test_certificate")
    assert titles(find(owner, "COA 114", ai.gateway()))[0] == "wrong.pdf"


def test_type_nobody_has_is_ignored(owner, folder, add, ai):
    add(folder, "order.pdf", "solvent price", doc_type="purchase_order")
    assert titles(find(owner, "invoice for solvent", ai.gateway())) == ["order.pdf"]


def test_exact_matches_survive_reranking(owner, folder, add, ai):
    for n in range(20):
        add(folder, f"chat-{n}.txt", "purity moisture colour result customer")
    add(folder, "a.pdf", "zzz", "yyy", codes=["114"])
    add(folder, "b.pdf", "xxx", codes=["114"])
    result = find(owner, "purity moisture colour result customer 114", ai.gateway())
    assert set(titles(result)[:2]) == {"a.pdf", "b.pdf"}
    assert len(result.hits) == 8
    assert len(ai.passages) == 15


def test_dates_help_but_never_exclude(owner, folder, add, ai):
    add(folder, "june.pdf", "solvent invoice", issued="2026-06-10")
    add(folder, "march.pdf", "solvent invoice", issued="2026-03-14")
    add(folder, "undated.pdf", "solvent invoice")
    found = titles(find(owner, "solvent from March 2026", ai.gateway(), "hybrid"))
    assert found[0] == "march.pdf" and len(found) == 3


def test_no_reranker_uses_fused_order_with_notice(owner, certificates, ai):
    result = find(owner, "purity of batch 114", ai.gateway(reranker=False))
    fused = find(owner, "purity of batch 114", ai.gateway(), "hybrid")
    assert titles(result) == titles(fused)
    assert len(result.notices) == 1 and fused.notices == []


@pytest.mark.parametrize("error", [ProviderUnavailable("down"), ProviderRateLimited(5)])
def test_rerank_failure_uses_fused_order_with_notice(owner, certificates, ai, error):
    ai.rerank_error = error
    result = find(owner, "purity of batch 114", ai.gateway())
    assert titles(result)[0] == "COA-114.pdf" and len(result.notices) == 1


@pytest.mark.parametrize("mode", ["meaning", "hybrid", "hybrid_rerank"])
def test_embedding_failure_falls_back_to_keyword_with_notice(owner, certificates, ai, mode):
    ai.embed_error = ProviderUnavailable("down")
    result = find(owner, "purity", ai.gateway(), mode)
    assert result.hits and len(result.notices) == 1


def test_private_company_search_uses_keyword_only(owner, certificates, ai):
    result = find(owner, "purity", ai.gateway("private"))
    assert result.hits and result.notices
    assert ai.calls == 0


def test_notices_use_plain_words(owner, certificates, ai):
    text = " ".join(find(owner, "purity", ai.gateway("private")).notices).lower()
    assert not any(word in text for word in ("chunk", "embedding", "vector", "rerank"))


def test_vectors_from_other_model_ignored(owner, folder, add, ai):
    add(folder, "old.pdf", "purity result", model="older-model")
    add(folder, "new.pdf", "purity result")
    assert titles(find(owner, "purity", ai.gateway(), "meaning")) == ["new.pdf"]


def test_nothing_to_search_makes_no_ai_call(company, folder, add, ai, make_user, make_document):
    make_document(folder, status="processing")
    staff = load_access(company.id, make_user(company, "staff").id)
    everyone = load_access(company.id, make_user(company).id)
    for access in (staff, everyone):
        result = find(access, "purity", ai.gateway())
        assert result.hits == [] and result.nothing_to_search
    assert ai.calls == 0


ODD = ["'; DROP TABLE chunk; --", "%", "((", "\\", "का", "🙂", "a:*&"]


@pytest.mark.parametrize("question", ODD)
@pytest.mark.parametrize("mode", MODES)
def test_odd_questions_do_not_break_search(owner, certificates, ai, question, mode):
    find(owner, question, ai.gateway(), mode)


# --- Over HTTP ---------------------------------------------------------------------------------


@pytest.fixture
def browser(company, folder, make_user, sign_in):
    return sign_in(make_user(company, "staff", [folder]))


def test_search_returns_files_once_each(browser, folder, add):
    add(folder, "SDS.pdf", "flash point heading", "flash point 27 °C", doc_type="safety_data_sheet")
    reply = browser.get("/api/search", params={"q": "flash point"}).json()
    (file,) = reply["files"]
    assert (file["title"], file["doc_type"]) == ("SDS.pdf", "safety_data_sheet")
    assert file["page"] in (1, 2) and "flash point" in file["excerpt"]
    assert reply["notices"] == []


@pytest.mark.parametrize("q", ["", "   ", "x" * 1001])
def test_question_that_is_empty_or_over_1000_characters_rejected(browser, q):
    assert browser.get("/api/search", params={"q": q}).status_code == 422


def test_signed_out_search_is_refused(client):
    assert client.get("/api/search", params={"q": "purity"}).status_code == 401


def test_searches_are_limited(browser, monkeypatch):
    from app.search import routes

    monkeypatch.setattr(routes, "SEARCHES_PER_MINUTE", 1)
    assert browser.get("/api/search", params={"q": "purity"}).status_code == 200
    assert browser.get("/api/search", params={"q": "purity"}).status_code == 429


# --- Changing the embedding model --------------------------------------------------------------


def test_reembed_fills_in_missing_vectors_for_every_company(
    owner, folder, add, ai, make_company, make_folder, db
):
    from app.reembed import reembed

    theirs = make_folder(make_company("Other"))
    add(theirs, "theirs.pdf", "purity", model="older-model")
    add(folder, "old.pdf", *[f"purity {n}" for n in range(120)], model="older-model")
    assert find(owner, "purity", ai.gateway(), "meaning").hits == []
    assert reembed("fake-embedder") == 121
    assert reembed("fake-embedder") == 0
    assert set(titles(find(owner, "purity", ai.gateway(), "meaning"))) == {"old.pdf"}


def test_service_login_cannot_list_companies(app_conn, make_company):
    import psycopg

    make_company()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        app_conn.execute("SELECT * FROM all_companies()")
