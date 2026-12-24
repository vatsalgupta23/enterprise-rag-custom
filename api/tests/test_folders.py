from uuid import uuid4

import pytest


@pytest.fixture
def company(make_company):
    return make_company()


@pytest.fixture
def owner(company, make_user, sign_in):
    return sign_in(make_user(company))


def names(reply):
    assert reply.status_code == 200, reply.text
    return [folder["name"] for folder in reply.json()]


def test_owner_lists_every_folder_and_staff_only_theirs(
    company, owner, make_folder, make_user, sign_in
):
    quality = make_folder(company, "Quality")
    make_folder(company, "Accounts")
    staff = sign_in(make_user(company, "staff", [quality]))
    assert names(owner.get("/api/folders")) == ["Accounts", "Quality"]
    assert names(staff.get("/api/folders")) == ["Quality"]


def test_owner_sees_who_has_access_and_staff_do_not(
    company, owner, make_folder, make_user, sign_in
):
    folder = make_folder(company)
    person = make_user(company, "staff", [folder])
    assert owner.get("/api/folders").json()[0]["user_ids"] == [str(person.id)]
    assert "user_ids" not in sign_in(person).get("/api/folders").json()[0]


def test_staff_cannot_manage_folders_or_list_people(company, make_folder, make_user, sign_in):
    folder = make_folder(company)
    person = make_user(company, "staff", [folder])
    staff = sign_in(person)
    assert staff.post("/api/folders", json={"name": "New"}).status_code == 403
    change = staff.put(f"/api/folders/{folder.id}/access", json={"user_ids": [str(person.id)]})
    assert change.status_code == 403
    assert staff.get("/api/users").status_code == 403


def test_signed_out_visitors_are_refused(client):
    for path in ("/api/folders", "/api/users", "/api/audit"):
        assert client.get(path).status_code == 401


def test_other_companys_folder_is_not_found(owner, make_company, make_folder):
    theirs = make_folder(make_company("Other"))
    for folder_id in (theirs.id, uuid4()):
        reply = owner.put(f"/api/folders/{folder_id}/access", json={"user_ids": []})
        assert reply.status_code == 404


def test_cannot_give_access_to_another_companys_user(
    company, owner, make_company, make_folder, make_user
):
    folder = make_folder(company)
    kept = make_user(company, "staff", [folder])
    stranger = make_user(make_company("Other"), "staff")
    reply = owner.put(f"/api/folders/{folder.id}/access", json={"user_ids": [str(stranger.id)]})
    assert reply.status_code == 404
    assert owner.get("/api/folders").json()[0]["user_ids"] == [str(kept.id)]


def test_access_list_is_replaced(company, owner, make_folder, make_user):
    folder = make_folder(company)
    make_user(company, "staff", [folder])
    new = make_user(company, "staff")
    body = {"user_ids": [str(new.id), str(new.id)]}
    assert owner.put(f"/api/folders/{folder.id}/access", json=body).status_code == 204
    assert owner.get("/api/folders").json()[0]["user_ids"] == [str(new.id)]


@pytest.mark.parametrize("name", ["", "   ", "x" * 81])
def test_folder_name_length(owner, name):
    assert owner.post("/api/folders", json={"name": name}).status_code == 422


def test_folder_name_is_unique_in_a_company(owner, make_company, make_folder):
    make_folder(make_company("Other"), "Quality")
    assert owner.post("/api/folders", json={"name": " Quality "}).status_code == 201
    assert owner.post("/api/folders", json={"name": "quality"}).status_code == 409


def test_owner_lists_only_their_own_people(company, owner, make_company, make_user):
    staff = make_user(company, "staff")
    make_user(make_company("Other"), "staff")
    people = owner.get("/api/users").json()
    assert {p["role"] for p in people} == {"owner", "staff"}
    assert str(staff.id) in {p["id"] for p in people}
    assert len(people) == 2
    assert all(set(p) == {"id", "name", "email", "role"} for p in people)
