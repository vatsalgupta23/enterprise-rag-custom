import pytest

from tests.conftest import PASSWORD


@pytest.fixture
def company(make_company):
    return make_company()


@pytest.fixture
def owner(company, make_user, sign_in):
    return sign_in(make_user(company, email="owner@example.test"))


def events(browser, **params):
    reply = browser.get("/api/audit", params=params)
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_staff_cannot_read_the_audit_trail(company, make_user, sign_in):
    assert sign_in(make_user(company, "staff")).get("/api/audit").status_code == 403


def test_access_change_writes_one_row(company, owner, make_folder, make_user):
    folder, person = make_folder(company), make_user(company, "staff")
    owner.put(f"/api/folders/{folder.id}/access", json={"user_ids": [str(person.id)]})
    changes = [e for e in events(owner) if e["action"] == "folder_access_changed"]
    assert len(changes) == 1
    assert changes[0]["target_id"] == str(folder.id)
    assert changes[0]["detail"] == {"user_ids": [str(person.id)]}
    assert changes[0]["user_name"] == "Owner"


def test_refused_change_writes_nothing(company, owner, make_folder):
    folder = make_folder(company)
    bad = {"user_ids": ["00000000-0000-0000-0000-000000000000"]}
    assert owner.put(f"/api/folders/{folder.id}/access", json=bad).status_code == 404
    assert "folder_access_changed" not in {e["action"] for e in events(owner)}


def test_sign_in_and_out_are_recorded(company, owner, make_user, sign_in):
    browser = sign_in(make_user(company, "staff"))
    browser.post("/api/auth/logout")
    assert [e["action"] for e in events(owner)] == ["logout", "login", "login"]


def test_failed_login_recorded_only_for_a_known_email(owner, new_client):
    browser = new_client()
    for email in ("owner@example.test", "nobody@example.test"):
        body = {"email": email, "password": PASSWORD + "x"}
        assert browser.post("/api/auth/login", json=body).status_code == 401
    failed = [e for e in events(owner) if e["action"] == "login_failed"]
    assert len(failed) == 1


def test_other_companys_events_are_hidden(owner, make_company, make_user, sign_in):
    sign_in(make_user(make_company("Other")))
    assert len(events(owner)) == 1


def test_paging_goes_backwards_without_gaps(owner):
    for n in range(4):
        assert owner.post("/api/folders", json={"name": f"F{n}"}).status_code == 201
    first = events(owner, limit=2)
    second = events(owner, limit=2, before=first[-1]["id"])
    ids = [e["id"] for e in first + second]
    assert ids == sorted(ids, reverse=True)
    assert [e["action"] for e in first + second] == ["folder_created"] * 4
    assert owner.get("/api/audit", params={"limit": 201}).status_code == 422


@pytest.mark.parametrize("before", ["0", "-1", str(2**63), "9" * 30])
def test_event_number_out_of_range_is_refused(owner, before):
    assert owner.get("/api/audit", params={"before": before}).status_code == 422
