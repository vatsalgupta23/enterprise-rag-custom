"""Creates the two fictional sample companies: python -m app.seed

Then uploads their documents, which the worker processes like any others.
Needs the owner's database login, because the running service cannot create companies.
"""

import json
from typing import Any
from uuid import UUID, uuid5

import psycopg
from psycopg.rows import dict_row

from app.access import load_access
from app.auth.passwords import hash_password
from app.db import Connection, set_company
from app.documents import service
from app.settings import get_settings

DEMO_PASSWORD = "sample-password-only"  # noqa: S105 - printed in the README; local demo only
NAMESPACE = UUID("6f0e2d0c-6f0b-4b8e-9d53-3b1f3f6f9a01")


def _manifest() -> dict[str, Any]:
    file = get_settings().sample_data_dir / "manifest.json"
    manifest: dict[str, Any] = json.loads(file.read_text(encoding="utf-8"))
    return manifest


def seed() -> dict[str, int]:
    settings = get_settings()
    if settings.is_production:
        raise SystemExit("Sample companies must never be created in production.")
    if settings.database_owner_url is None:
        raise SystemExit("DATABASE_OWNER_URL is required to create the sample companies.")
    manifest = _manifest()
    made = {"companies": 0, "folders": 0, "people": 0}
    with psycopg.Connection[dict[str, Any]].connect(
        settings.database_owner_url.get_secret_value(), row_factory=dict_row
    ) as conn:
        for company in manifest["companies"]:
            _seed_company(conn, company, made)
    return made


def _seed_company(conn: Connection, company: dict[str, Any], made: dict[str, int]) -> None:
    slug = company["slug"]
    company_id = uuid5(NAMESPACE, slug)
    set_company(conn, company_id)
    made["companies"] += conn.execute(
        "INSERT INTO company (id, name, data_class) VALUES (%s, %s, 'fictional') "
        "ON CONFLICT DO NOTHING",
        [company_id, company["name"]],
    ).rowcount
    for name in company["folders"]:
        made["folders"] += conn.execute(
            "INSERT INTO folder (id, company_id, name) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            [uuid5(NAMESPACE, f"{slug}/{name}"), company_id, name],
        ).rowcount
    for person in company["people"]:
        user_id = uuid5(NAMESPACE, person["email"])
        added = conn.execute(
            "INSERT INTO app_user (id, company_id, email, name, password_hash, role) "
            "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
            [
                user_id,
                company_id,
                person["email"],
                person["name"],
                hash_password(DEMO_PASSWORD),
                person["role"],
            ],
        ).rowcount
        made["people"] += added
        for name in person["folders"] if added else ():
            conn.execute(
                "INSERT INTO folder_access (company_id, folder_id, user_id) VALUES (%s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                [company_id, uuid5(NAMESPACE, f"{slug}/{name}"), user_id],
            )


def upload_samples() -> int:
    """Uploads each sample as its company's owner. Returns how many were not there already."""
    manifest = _manifest()
    owners = {}
    for company in manifest["companies"]:
        email = next(p["email"] for p in company["people"] if p["role"] == "owner")
        owners[company["slug"]] = load_access(
            uuid5(NAMESPACE, company["slug"]), uuid5(NAMESPACE, email)
        )
    added = 0
    for document in manifest["documents"]:
        slug, file = document["company"], get_settings().sample_data_dir / document["file"]
        access = owners[slug]
        if access is None:
            raise SystemExit("Create the sample companies first.")
        folder_id = uuid5(NAMESPACE, f"{slug}/{document['folder']}")
        try:
            # The same ids every time, so that repeated evals see the same order.
            document_id = uuid5(NAMESPACE, document["file"])
            service.upload(access, folder_id, file.name, file.read_bytes(), document_id)
            added += 1
        except service.Duplicate:
            pass
    return added


if __name__ == "__main__":
    print("Created:", seed())
    print("Documents sent for processing:", upload_samples())
