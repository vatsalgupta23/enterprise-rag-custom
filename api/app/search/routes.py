import re
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

from app.access import CurrentAccess
from app.auth.rate_limit import limit
from app.providers.gateway import gateway_for
from app.search.query_plan import MAX_QUESTION, plan_query
from app.search.service import Hit, search
from app.text import STORABLE

router = APIRouter(tags=["search"])

SEARCHES_PER_MINUTE = 60
EXCERPT, EXCERPT_LINES = 300, 2


class Search(BaseModel):
    q: Annotated[str, StringConstraints(max_length=MAX_QUESTION, pattern=STORABLE)]


@router.post("/search")
def find_files(access: CurrentAccess, body: Search) -> dict[str, Any]:
    """The files that best match, without writing an answer. Works when the AI is unavailable.

    A POST, because addresses end up in logs and questions must not.
    """
    q = body.q
    if not q.strip():
        raise HTTPException(422, "Type something to search for.")
    limit(f"search:{access.user_id}", SEARCHES_PER_MINUTE, 60)
    gateway = gateway_for(access.data_class)
    result = search(access, plan_query(q, [], gateway), "hybrid_rerank", gateway)
    return {
        "files": files_of(result.hits, q),
        "notices": result.notices,
        "nothing_to_search": result.nothing_to_search,
    }


def files_of(hits: list[Hit], question: str) -> list[dict[str, Any]]:
    """One entry for each document, in order, pointing at its best page."""
    files: dict[Any, dict[str, Any]] = {}
    for hit in hits:
        files.setdefault(
            hit.document_id,
            {
                "document_id": hit.document_id,
                "title": hit.title,
                "doc_type": hit.doc_type,
                "page": hit.page_from,
                "excerpt": _excerpt(hit.text, question),
            },
        )
    return list(files.values())


def _excerpt(text: str, question: str) -> str:
    """The lines of a passage that share the most words with the question, as plain text."""
    wanted = set(re.findall(r"\w{2,}", question.lower()))
    # The first paragraph only repeats what the document is.
    body = text.split("\n\n", 1)[-1]
    rows = (re.sub(r"[\s|#]+", " ", line).strip() for line in body.splitlines())
    lines = [row for row in rows if re.search(r"\w", row)]
    ranked = sorted(lines, key=lambda row: -len(wanted & set(re.findall(r"\w+", row.lower()))))
    best = set(ranked[:EXCERPT_LINES])
    return "\n".join(line for line in lines if line in best)[:EXCERPT]
