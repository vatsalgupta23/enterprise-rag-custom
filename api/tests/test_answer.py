import json
import logging

import pytest

from app.access import load_access
from app.answer import service
from app.answer.citations import NOT_FOUND_TEXT
from app.providers.base import ProviderRateLimited, ProviderUnavailable, Usage
from app.providers.fakes import FakeEmbedder, FakeLanguageModel, FakeReranker
from app.providers.gateway import AiGateway


class Scripted(FakeLanguageModel):
    """Gives a set answer, optionally failing after some pieces."""

    safe_for_private_data = False

    def __init__(self, *pieces, error=None):
        self.pieces, self.error = pieces, error
        self.calls, self.prompts = 0, []

    def generate_json(self, system, user, schema):
        self.calls += 1
        return super().generate_json(system, user, schema)

    def stream_text(self, system, user):
        self.calls += 1
        self.prompts.append(user)
        yield from self.pieces
        if self.error:
            raise self.error
        yield Usage(self.model_id, 100, 20)


class CountingEmbedder(FakeEmbedder):
    def __init__(self):
        self.calls = 0

    def embed(self, texts, kind):
        self.calls += 1
        return super().embed(texts, kind)


@pytest.fixture
def company(make_company):
    return make_company()


@pytest.fixture
def folder(company, make_folder):
    return make_folder(company)


@pytest.fixture
def certificate(add, folder):
    return add(folder, "COA-114.pdf", "Batch 114\n\nPurity 99.2 %", codes=["114"])


@pytest.fixture
def user(company, folder, make_user):
    return make_user(company, "staff", [folder])


@pytest.fixture
def staff(company, user):
    return load_access(company.id, user.id)


@pytest.fixture
def reply(monkeypatch):
    """Sets what the language model will say to requests over HTTP."""

    def use(*pieces, error=None):
        model = Scripted(*pieces, error=error)
        gateway = AiGateway("fictional", model, FakeEmbedder(), FakeReranker())
        monkeypatch.setattr("app.answer.routes.gateway_for", lambda data_class: gateway)
        return model

    return use


def gateway(model, embedder=None, data_class="fictional"):
    return AiGateway(data_class, model, embedder or FakeEmbedder(), FakeReranker())


def ask(browser, question="purity of batch 114", conversation_id=None):
    body = {"question": question, "conversation_id": conversation_id}
    response = browser.post("/api/ask", json=body)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    events = []
    for block in response.text.strip().split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def count(db, company, table):
    with db.transaction():
        db.execute("SELECT set_config('app.company_id', %s, true)", [str(company.id)])
        return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def test_answer_streams_then_is_replaced_by_the_checked_one(
    sign_in, user, certificate, reply, db, company
):
    reply("Purity was ", "99.2 % [1]", " and clear [9].")
    events = ask(sign_in(user))
    assert [name for name, _ in events if name != "delta"] == ["status", "status", "final"]
    assert "".join(d["text"] for n, d in events if n == "delta") == (
        "Purity was 99.2 % [1] and clear [9]."
    )
    final = events[-1][1]
    assert final["found"] and final["text"] == "Purity was 99.2 % [1] and clear."
    (citation,) = final["citations"]
    assert citation["document_id"] == str(certificate.id) and citation["title"] == "COA-114.pdf"
    assert len(final["notices"]) == 1  # part of it had no source
    for table in ("conversation", "message", "message_citation", "trace", "trace_passage"):
        assert count(db, company, table) == 1, table


def test_not_found_lists_closest_files(sign_in, user, certificate, reply):
    reply("NOT_", "FOUND")
    events = ask(sign_in(user))
    assert not [data for name, data in events if name == "delta"]  # the marker never flashes up
    final = events[-1][1]
    assert not final["found"] and final["text"] == NOT_FOUND_TEXT
    assert [file["title"] for file in final["files"]] == ["COA-114.pdf"]


def test_no_folders_or_no_ready_documents_makes_no_ai_call(
    company, folder, make_user, make_document
):
    make_document(folder, status="processing")
    for person in (make_user(company, "staff"), make_user(company)):
        model, embedder = Scripted("x"), CountingEmbedder()
        access = load_access(company.id, person.id)
        first = list(service.answer_question(access, None, "Purity?", gateway(model, embedder)))
        final = first[-1].data
        again = service.answer_question(
            access, final["conversation_id"], "And moisture?", gateway(model, embedder)
        )
        assert list(again)[-1].data["nothing_to_search"]
        assert not final["found"] and "no documents" in final["text"].lower()
        assert model.calls == embedder.calls == 0


def test_connection_drop_midway_saves_no_half_answer(staff, certificate, db, company):
    events = service.answer_question(staff, None, "purity 114", gateway(Scripted("Purity ", "is")))
    while next(events).name != "delta":
        pass
    events.close()
    for table in ("conversation", "message", "trace"):
        assert count(db, company, table) == 0


@pytest.mark.parametrize("error", [ProviderUnavailable("down"), ProviderRateLimited(60, True)])
@pytest.mark.parametrize("pieces", [(), ("Purity was 99",)])
def test_model_down_returns_files_and_notice(sign_in, user, certificate, reply, error, pieces):
    reply(*pieces, error=error)
    name, final = ask(sign_in(user))[-1]
    assert name == "final" and not final["found"]
    assert "99" not in final["text"]
    assert [file["title"] for file in final["files"]] == ["COA-114.pdf"]
    assert final["text"] != NOT_FOUND_TEXT  # it was not looked for, so do not say it is missing


def test_private_company_gets_files_but_no_answer(make_company, make_folder, make_user, add):
    company = make_company("Private", data_class="private")
    add(make_folder(company), "COA-114.pdf", "Purity 99.2 %", codes=["114"])
    model = Scripted("Purity [1]")
    access = load_access(company.id, make_user(company).id)
    events = service.answer_question(access, None, "purity 114", gateway(model, None, "private"))
    final = list(events)[-1].data
    assert final["files"] and not final["found"] and model.calls == 0


def test_unexpected_error_is_a_plain_event(sign_in, user, certificate, reply, caplog):
    reply("Purity", error=RuntimeError("secret passage"))
    name, data = ask(sign_in(user))[-1]
    assert name == "error" and "secret" not in str(data) + caplog.text


def test_follow_up_continues_the_conversation(sign_in, user, certificate, reply):
    model = reply("Purity 99.2 % [1]")
    browser = sign_in(user)
    first = ask(browser)[-1][1]
    second = ask(browser, "and for the same batch, moisture?", first["conversation_id"])[-1][1]
    assert second["conversation_id"] == first["conversation_id"]
    assert model.calls == 3  # two answers and one rewrite
    (talk,) = browser.get("/api/conversations").json()
    assert talk["title"] == "purity of batch 114"
    messages = browser.get(f"/api/conversations/{talk['id']}").json()["messages"]
    assert [m["question"] for m in messages] == [
        "purity of batch 114",
        "and for the same batch, moisture?",
    ]


def test_staff_cannot_read_others_conversations_or_any_trace(
    company, folder, certificate, make_company, make_user, sign_in, user, reply
):
    reply("Purity 99.2 % [1]")
    talk = ask(sign_in(user))[-1][1]["conversation_id"]
    owner = sign_in(make_user(company))
    trace = owner.get("/api/traces").json()[0]["id"]
    colleague = sign_in(make_user(company, "staff", [folder]))
    for browser in (colleague, owner, sign_in(make_user(make_company("Other")))):
        assert browser.get("/api/conversations").json() == []
        assert browser.get(f"/api/conversations/{talk}").status_code == 404
        body = {"question": "more?", "conversation_id": talk}
        assert browser.post("/api/ask", json=body).status_code == 404
    for browser in (colleague, sign_in(user)):
        assert browser.get("/api/traces").status_code == 403
        assert browser.get(f"/api/traces/{trace}").status_code == 403


def test_owner_sees_company_traces_only(
    company, certificate, make_company, make_user, sign_in, user, reply
):
    reply("Purity 99.2 % [1]")
    ask(sign_in(user))
    owner, stranger = sign_in(make_user(company)), sign_in(make_user(make_company("Other")))
    (listed,) = owner.get("/api/traces").json()
    assert listed["question"] == "purity of batch 114" and listed["found"]
    trace = owner.get(f"/api/traces/{listed['id']}").json()
    assert trace["answer"] == "Purity 99.2 % [1]"
    assert (trace["input_tokens"], trace["output_tokens"]) == (100, 20)
    assert trace["steps"]["seconds"]["answer"] >= 0
    (passage,) = trace["passages"]
    assert passage["title"] == "COA-114.pdf" and "99.2 %" in passage["text"]
    assert stranger.get("/api/traces").json() == []
    assert stranger.get(f"/api/traces/{listed['id']}").status_code == 404


def test_deleted_document_shows_as_deleted_in_history(
    company, certificate, sign_in, user, make_user, reply
):
    reply("Purity 99.2 % [1]")
    browser, owner = sign_in(user), sign_in(make_user(company))
    talk = ask(browser)[-1][1]["conversation_id"]

    def cited():
        return browser.get(f"/api/conversations/{talk}").json()["messages"][0]["citations"][0]

    assert (cited()["deleted"], cited()["can_open"]) == (False, True)
    assert owner.delete(f"/api/documents/{certificate.id}").status_code == 204
    assert (cited()["title"], cited()["deleted"]) == ("COA-114.pdf", True)
    assert not cited()["can_open"]
    trace = owner.get("/api/traces").json()[0]["id"]
    assert owner.get(f"/api/traces/{trace}").json()["passages"] == []


def test_lost_folder_access_closes_the_source(
    company, folder, certificate, sign_in, user, make_user, reply
):
    reply("Purity 99.2 % [1]")
    browser = sign_in(user)
    talk = ask(browser)[-1][1]["conversation_id"]
    owner = sign_in(make_user(company))
    owner.put(f"/api/folders/{folder.id}/access", json={"user_ids": []})
    (message,) = browser.get(f"/api/conversations/{talk}").json()["messages"]
    assert message["answer"] == "Purity 99.2 % [1]"
    assert not message["citations"][0]["can_open"] and not message["citations"][0]["deleted"]


def test_document_deleted_while_answering(staff, certificate, company, db, make_user):
    from app.documents.service import delete

    owner = load_access(company.id, make_user(company).id)
    events = service.answer_question(staff, None, "purity 114", gateway(Scripted("A", " [1]")))
    while next(events).name != "delta":
        pass
    delete(owner, certificate.id)
    final = list(events)[-1]
    assert final.name == "final"
    assert count(db, company, "message") == 1 and count(db, company, "trace_passage") == 0


def test_question_is_audited_without_its_text(
    company, certificate, sign_in, user, make_user, reply
):
    reply("Purity 99.2 % [1]")
    ask(sign_in(user), "purity of batch 114 secretword")
    events = sign_in(make_user(company)).get("/api/audit").json()
    (event,) = [e for e in events if e["action"] == "question_asked"]
    assert event["target_type"] == "message" and "secretword" not in str(event)


def test_logs_contain_no_question_or_passage_text(
    caplog, sign_in, user, folder, certificate, reply, company
):
    caplog.set_level(logging.DEBUG)
    for error in (None, ProviderUnavailable("down"), RuntimeError("Purity 99.2 %")):
        reply("Purity 99.2 % [1]", error=error)
        ask(sign_in(user), "tell me the purity secretword")
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    everything = ours + "\n".join(
        r.getMessage() for r in caplog.records if r.name.startswith(("uvicorn", "celery"))
    )
    assert ours  # the failures were logged
    assert "secretword" not in everything and "99.2" not in everything


@pytest.mark.parametrize("question", ["", "   ", "x" * 1001])
def test_empty_or_long_question_rejected(sign_in, user, question):
    assert sign_in(user).post("/api/ask", json={"question": question}).status_code == 422


def test_signed_out_question_is_refused(client):
    assert client.post("/api/ask", json={"question": "purity"}).status_code == 401


def test_questions_are_limited(sign_in, user, certificate, reply):
    reply("Purity [1]")
    browser = sign_in(user)
    codes = [browser.post("/api/ask", json={"question": "purity"}).status_code for _ in range(21)]
    assert codes == [200] * 20 + [429]


def test_fake_model_cites_or_declines():
    """The offline demo and browser tests rely on this."""
    from app.answer.prompt import SYSTEM, build_prompt
    from tests.test_citations import HITS

    def say(question):
        pieces = FakeLanguageModel().stream_text(SYSTEM, build_prompt(question, HITS))
        return "".join(piece for piece in pieces if isinstance(piece, str))

    assert say("What is the purity?") == "Purity 99.2 % [1]"
    assert say("Who is the managing director?") == "NOT_FOUND"
