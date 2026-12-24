"""Search by the words themselves, with BM25."""

from uuid import UUID

from app.db import Connection


def by_keyword(conn: Connection, text: str, document_ids: list[UUID], limit: int) -> list[UUID]:
    """Passages that share words with the text, best first.

    The scores stay here. They depend slightly on how common a word is across every company, so
    they must never leave the service.
    """
    rows = conn.execute(
        """SELECT id FROM (
             SELECT id, text <@> to_bm25query(%(text)s, 'chunk_text_bm25') AS score
             FROM chunk WHERE document_id = ANY(%(documents)s)
             ORDER BY score LIMIT %(limit)s
           ) best WHERE score < 0 ORDER BY score, id""",
        {"text": text, "documents": document_ids, "limit": limit},
    ).fetchall()
    return [row["id"] for row in rows]
