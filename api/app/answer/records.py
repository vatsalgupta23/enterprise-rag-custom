"""Reading back past conversations, and the owner's view of how answers were made."""

from typing import Any
from uuid import UUID

from app.access import Access
from app.db import company_tx
from app.folders.service import NotFound


def list_conversations(access: Access, limit: int) -> list[dict[str, Any]]:
    """The person's own conversations, latest first, named after their first question."""
    with company_tx(access.company_id) as conn:
        return conn.execute(
            """SELECT c.id, c.created_at, first.question AS title
               FROM conversation c CROSS JOIN LATERAL (
                 SELECT question FROM message m WHERE m.conversation_id = c.id
                 ORDER BY m.created_at LIMIT 1) first
               WHERE c.user_id = %s ORDER BY c.created_at DESC LIMIT %s""",
            [access.user_id, limit],
        ).fetchall()


def get_conversation(access: Access, conversation_id: UUID) -> dict[str, Any]:
    with company_tx(access.company_id) as conn:
        own = conn.execute(
            "SELECT id, created_at FROM conversation WHERE id = %s AND user_id = %s",
            [conversation_id, access.user_id],
        ).fetchone()
        if own is None:
            raise NotFound
        messages = conn.execute(
            """SELECT id, question, answer, found, notices, created_at FROM message
               WHERE conversation_id = %s ORDER BY created_at""",
            [conversation_id],
        ).fetchall()
        citations = conn.execute(
            """SELECT c.message_id, c.number, c.document_id, c.document_title AS title,
                      c.page_from, c.page_to, c.document_id IS NULL AS deleted,
                      coalesce(d.folder_id = ANY(%s), false) AS can_open
               FROM message_citation c JOIN message m ON m.id = c.message_id
               LEFT JOIN document d ON d.id = c.document_id
               WHERE m.conversation_id = %s ORDER BY c.number""",
            [list(access.folder_ids), conversation_id],
        ).fetchall()
    for message in messages:
        message["citations"] = [
            {key: value for key, value in citation.items() if key != "message_id"}
            for citation in citations
            if citation["message_id"] == message["id"]
        ]
    return {**own, "messages": messages}


def list_traces(access: Access, limit: int) -> list[dict[str, Any]]:
    with company_tx(access.company_id) as conn:
        return conn.execute(
            """SELECT t.id, t.created_at, t.model, t.input_tokens, t.output_tokens,
                      m.question, m.found, u.name AS user_name
               FROM trace t JOIN message m ON m.id = t.message_id
               LEFT JOIN app_user u ON u.id = t.user_id
               ORDER BY t.created_at DESC LIMIT %s""",
            [limit],
        ).fetchall()


def get_trace(access: Access, trace_id: UUID) -> dict[str, Any]:
    with company_tx(access.company_id) as conn:
        trace = conn.execute(
            """SELECT t.id, t.created_at, t.steps, t.model, t.input_tokens, t.output_tokens,
                      m.question, m.answer, m.found, m.notices, u.name AS user_name
               FROM trace t JOIN message m ON m.id = t.message_id
               LEFT JOIN app_user u ON u.id = t.user_id WHERE t.id = %s""",
            [trace_id],
        ).fetchone()
        if trace is None:
            raise NotFound
        trace["passages"] = conn.execute(
            """SELECT p.number, p.document_id, d.title, p.page_from, p.page_to, p.score, p.text,
                      EXISTS (SELECT 1 FROM message_citation c JOIN trace t
                                ON t.message_id = c.message_id
                              WHERE t.id = p.trace_id AND c.number = p.number) AS cited
               FROM trace_passage p JOIN document d ON d.id = p.document_id
               WHERE p.trace_id = %s ORDER BY p.number""",
            [trace_id],
        ).fetchall()
    return trace
