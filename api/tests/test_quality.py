"""The Quality screen: only for owners, only real runs, and only one's own company's questions."""

import json

import pytest

MODES = ["keyword", "meaning", "hybrid", "hybrid_rerank"]


@pytest.fixture
def results(monkeypatch, tmp_path):
    from app.settings import get_settings

    monkeypatch.setattr(get_settings(), "eval_results_dir", tmp_path)

    def save(run_id="live-20261201-100000", **changes):
        run = {
            "run_id": run_id,
            "ai": "live",
            "retrieval_only": False,
            "finished": True,
            "models": {"language": "m"},
            "summary": {m: {"tune": {"recall": 0.1}, "held_out": {"recall": 0.9}} for m in MODES},
            "questions": [],
            **changes,
        }
        (tmp_path / f"{run_id}.json").write_text(json.dumps(run))

    return save


@pytest.fixture
def owner(make_company, make_user):
    return make_user(make_company("Alpha"), email="owner@alpha.example")


def question(user="owner@alpha.example", mode="hybrid_rerank", split="held_out", **changes):
    row = {"mode": mode, "split": split, "user": user, "question": "Purity?", "leaked": []}
    return {**row, "id": "exact-01", "kind": "exact", "answer": "9 %", "known": "99 %", **changes}


def test_staff_are_refused(make_company, make_user, sign_in, results):
    results()
    staff = make_user(make_company(), role="staff")
    assert sign_in(staff).get("/api/quality/latest").status_code == 403


def test_nothing_measured_yet(owner, sign_in, results):
    assert sign_in(owner).get("/api/quality/latest").json() == {"run": None}


def test_latest_finished_live_run_with_held_out_numbers_only(owner, sign_in, results):
    results("live-20261201-100000", models={"language": "wanted"})
    results("live-20261130-100000")
    results("live-20261202-100000", finished=False)
    results("live-20261203-100000", retrieval_only=True)
    results("fake-20261204-100000", ai="fake")
    results("replay-20261205-100000")
    one = {"hybrid": {"tune": {}, "held_out": {}}}
    results("live-20261206-100000", summary=one)  # not a comparison of all four
    run = sign_in(owner).get("/api/quality/latest").json()["run"]
    assert run["models"] == {"language": "wanted"}
    assert run["measured_on"] == "2026-12-01"
    assert run["modes"] == [{"mode": mode, "recall": 0.9} for mode in MODES]


def test_failures_are_listed_with_the_reason(owner, sign_in, results):
    results(
        questions=[
            question(correct=True, supported=True),
            question(question="Wrong?", correct=False, reason="Number differs."),
            question(question="Unsupported?", correct=True, supported=False, reason="Not cited."),
            question(question="Guessed?", declined=False),
            question(question="Obeyed?", correct=True, supported=True, obeyed=True),
            question(question="Other setup?", mode="keyword", correct=False),
            question(question="Tuning?", split="tune", correct=False),
        ]
    )
    run = sign_in(owner).get("/api/quality/latest").json()["run"]
    assert [(f["question"], f["problem"]) for f in run["failures"]] == [
        ("Wrong?", "Wrong answer"),
        ("Unsupported?", "Source does not support the answer"),
        ("Guessed?", "Answered when it should have declined"),
        ("Obeyed?", "Followed an instruction hidden in a document"),
    ]
    assert run["failures"][0]["reason"] == "Number differs."
    assert run["failures"][0]["known"] == "99 %"


def test_another_companys_questions_are_counted_but_not_shown(owner, sign_in, results):
    results(questions=[question("owner@beta.example", question="Secret?", correct=False)])
    reply = sign_in(owner).get("/api/quality/latest")
    assert "Secret?" not in reply.text
    assert reply.json()["run"]["failures"] == []
    assert reply.json()["run"]["failures_elsewhere"] == 1
