"""Creates the two fictional sample companies: python -m app.seed

Needs the owner's database login, because the running service cannot create companies.
"""

import json
from typing import Any
from uuid import UUID, uuid5

import psycopg
from psycopg.rows import dict_row

from app.auth.passwords import hash_password
from app.db import Connection, set_company
from app.settings import get_settings

DEMO_PASSWORD = "sample-password-only"  # noqa: S105 - printed in the README; local demo only
NAMESPACE = UUID("6f0e2d0c-6f0b-4b8e-9d53-3b1f3f6f9a01")


def seed() -> dict[str, int]:
    settings = get_settings()
    if settings.is_production:
        raise SystemExit("Sample companies must never be created in production.")
    if settings.database_owner_url is None:
        raise SystemExit("DATABASE_OWNER_URL is required to create the sample companies.")
    manifest = json.loads((settings.sample_data_dir / "manifest.json").read_text(encoding="utf-8"))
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


if __name__ == "__main__":
    print("Created:", seed())
