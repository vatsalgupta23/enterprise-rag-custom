import pytest

from app.auth import rate_limit
from app.auth.passwords import hash_password
from tests.conftest import PASSWORD


@pytest.fixture
def user(make_company, make_user):
    return make_user(make_company(), email="asha@example.test")


def login(client, email="asha@example.test", password=PASSWORD, **kwargs):
    return client.post("/api/auth/login", json={"email": email, "password": password}, **kwargs)


def test_login_sets_safe_cookie(client, user):
    reply = login(client)
    assert reply.status_code == 200
    cookie = reply.headers["set-cookie"].lower()
    assert cookie.startswith("rag_session=")
    for part in ("httponly", "samesite=lax", "path=/", "max-age=43200"):
        assert part in cookie


def test_me_describes_the_signed_in_user(client, user):
    login(client)
    assert client.get("/api/auth/me").json() == {
        "id": str(user.id),
        "email": "asha@example.test",
        "name": "Owner",
        "role": "owner",
        "company": {"name": "Company", "data_class": "fictional"},
    }


def test_email_is_not_case_sensitive(client, user):
    assert login(client, email=" Asha@Example.test ").status_code == 200


def test_unknown_email_and_wrong_password_look_the_same(client, user):
    unknown = login(client, email="nobody@example.test")
    wrong = login(client, password="wrong password here")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json() == wrong.json()


def test_sixth_attempt_is_limited(client, user):
    for _ in range(5):
        assert login(client, password="wrong password here").status_code == 401
    reply = login(client)  # even the right password has to wait
    assert reply.status_code == 429
    assert 0 < int(reply.headers["retry-after"]) <= 900


def test_successful_logins_do_not_use_up_attempts(client, user):
    assert [login(client).status_code for _ in range(7)] == [200] * 7


def test_one_address_cannot_try_many_emails(client, user):
    codes = [login(client, email=f"user{n}@example.test").status_code for n in range(21)]
    assert codes == [401] * 20 + [429]


def test_made_up_forwarded_address_does_not_dodge_the_limit(client, user):
    codes = [
        login(
            client, email=f"user{n}@example.test", headers={"X-Forwarded-For": f"10.0.0.{n}"}
        ).status_code
        for n in range(21)
    ]
    assert codes[-1] == 429


def test_logout_kills_session_on_server(client, user):
    login(client)
    token = client.cookies["rag_session"]
    assert client.post("/api/auth/logout").status_code == 204
    assert "rag_session" not in client.cookies
    client.cookies.set("rag_session", token)
    assert client.get("/api/auth/me").status_code == 401


def test_expired_session_rejected(client, user, db):
    login(client)
    with db.transaction():
        db.execute("SELECT set_config('app.company_id', %s, true)", [str(user.company.id)])
        assert db.execute("UPDATE session SET expires_at = now()").rowcount == 1
    assert client.get("/api/auth/me").status_code == 401


def test_made_up_token_rejected(client, user):
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.set("rag_session", "x" * 43)
    assert client.get("/api/auth/me").status_code == 401


def test_token_is_not_stored_in_plain_text(client, user, db):
    login(client)
    token = client.cookies["rag_session"]
    with db.transaction():
        db.execute("SELECT set_config('app.company_id', %s, true)", [str(user.company.id)])
        stored = db.execute("SELECT token_hash FROM session").fetchall()
    assert len(stored) == 1
    assert token.encode() not in stored[0][0]


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": ""},
        {"X-Requested-With": ""},
    ],
)
def test_write_without_origin_or_header_rejected(client, user, headers):
    assert login(client, headers=headers).status_code == 403


def test_removed_folder_access_applies_to_next_request(
    sign_in, make_company, make_user, make_folder, db
):
    from app.access import load_access

    company = make_company()
    folder = make_folder(company)
    staff = make_user(company, "staff", [folder])
    assert load_access(company.id, staff.id).folder_ids == (folder.id,)
    with db.transaction():
        db.execute("SELECT set_config('app.company_id', %s, true)", [str(company.id)])
        db.execute("DELETE FROM folder_access")
    assert load_access(company.id, staff.id).folder_ids == ()


def test_owner_has_every_folder(make_company, make_user, make_folder):
    from app.access import load_access

    company = make_company()
    folders = {make_folder(company, name).id for name in ("Quality", "Accounts")}
    make_folder(make_company("Other"))
    assert set(load_access(company.id, make_user(company).id).folder_ids) == folders


def test_errors_never_repeat_what_was_sent(client):
    reply = client.post("/api/auth/login", json={"email": 5, "password": "my secret words"})
    assert reply.status_code == 422
    assert "secret" not in reply.text


def test_unexpected_error_gives_plain_message(new_client, user, monkeypatch):
    from fastapi.testclient import TestClient

    from app.auth import routes
    from app.main import create_app
    from tests.conftest import WRITE_HEADERS

    def broken(*_):
        raise RuntimeError("password=hunter2")

    monkeypatch.setattr(routes, "find_user", broken)
    browser = TestClient(create_app(), headers=WRITE_HEADERS, raise_server_exceptions=False)
    reply = login(browser)
    assert reply.status_code == 500
    assert "hunter2" not in reply.text


def test_api_replies_are_not_cached_or_sniffed(client):
    headers = client.get("/api/health").headers
    assert headers["cache-control"] == "no-store"
    assert headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("length", [11, 129])
def test_password_length_is_limited(length):
    with pytest.raises(ValueError, match="12 to 128"):
        hash_password("a" * length)


def test_giving_back_after_the_window_ends_leaves_no_counter_behind(client, monkeypatch):
    # The counter can run out between looking for it and changing it.
    monkeypatch.setattr(type(rate_limit._redis()), "exists", lambda *_: 1)
    rate_limit.give_back("ended-window")
    assert rate_limit._redis().get(rate_limit._name("ended-window")) is None
