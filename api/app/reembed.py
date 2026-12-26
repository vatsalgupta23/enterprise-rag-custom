"""Prepares every document for another embedding model: python -m app.reembed --model <id>

Run it before changing EMBEDDING_MODEL. Search keeps using the old vectors until then. It can be
stopped and run again, and only does what is missing.
"""

import argparse
from uuid import UUID

import psycopg

from app.db import company_tx
from app.providers.base import Embedder, PrivateDataNotAllowed, ProviderRateLimited
from app.providers.gateway import embedder_for
from app.settings import get_settings

BATCH = 50


def reembed(model: str) -> int:
    """Returns how many passages were done."""
    owner_url = get_settings().database_owner_url
    if owner_url is None:
        raise SystemExit("DATABASE_OWNER_URL is required to visit every company.")
    with psycopg.connect(owner_url.get_secret_value()) as conn:
        companies = conn.execute("SELECT id, data_class FROM all_companies()").fetchall()
    done = 0
    for company_id, data_class in companies:
        embedder = embedder_for(data_class, model)
        try:
            while count := _batch(company_id, embedder):
                done += count
        except PrivateDataNotAllowed:
            print(f"Company {company_id} skipped: {model} is not cleared for private documents.")
        except ProviderRateLimited:
            raise SystemExit(f"Usage limit reached after {done}. Run again to continue.") from None
    return done


def _batch(company_id: UUID, embedder: Embedder) -> int:
    with company_tx(company_id) as conn:
        rows = conn.execute(
            """SELECT c.id, c.text FROM chunk c WHERE NOT EXISTS (
                 SELECT 1 FROM chunk_embedding e WHERE e.chunk_id = c.id AND e.model = %s)
               ORDER BY c.id LIMIT %s""",
            [embedder.model_id, BATCH],
        ).fetchall()
    if not rows:
        return 0
    vectors = embedder.embed([row["text"] for row in rows], "document")
    with company_tx(company_id) as conn, conn.cursor() as cursor:
        # Selecting from chunk skips any passage deleted in the meantime.
        cursor.executemany(
            """INSERT INTO chunk_embedding (company_id, chunk_id, model, embedding)
               SELECT company_id, id, %s, %s::vector FROM chunk WHERE id = %s
               ON CONFLICT DO NOTHING""",
            [
                [embedder.model_id, str(vector), row["id"]]
                for row, vector in zip(rows, vectors, strict=True)
            ],
        )
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True)
    print("Passages done:", reembed(parser.parse_args().model))
