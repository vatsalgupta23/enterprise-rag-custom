"""Search by meaning: compares the question's vector with every passage the person may see."""

from uuid import UUID

from app.db import Connection


def by_meaning(
    conn: Connection, vector: list[float], model: str, document_ids: list[UUID], limit: int
) -> list[UUID]:
    """An exact comparison, best first. Vectors made by another model are never compared."""
    rows = conn.execute(
        """SELECT c.id FROM chunk c
           JOIN chunk_embedding e ON e.chunk_id = c.id AND e.model = %(model)s
           WHERE c.document_id = ANY(%(documents)s)
           ORDER BY e.embedding <=> %(vector)s::vector, c.id LIMIT %(limit)s""",
        {"model": model, "documents": document_ids, "vector": str(vector), "limit": limit},
    ).fetchall()
    return [row["id"] for row in rows]
