from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query

from app.access import CurrentAccess
from app.auth.rate_limit import limit
from app.providers.gateway import gateway_for
from app.search.query_plan import MAX_QUESTION, plan_query
from app.search.service import Hit, search

router = APIRouter(tags=["search"])

SEARCHES_PER_MINUTE = 60
EXCERPT = 300


@router.get("/search")
def find_files(
    access: CurrentAccess, q: Annotated[str, Query(max_length=MAX_QUESTION)]
) -> dict[str, Any]:
    """The files that best match, without writing an answer. Works when the AI is unavailable."""
    if not q.strip():
        raise HTTPException(422, "Type something to search for.")
    limit(f"search:{access.user_id}", SEARCHES_PER_MINUTE, 60)
    gateway = gateway_for(access.data_class)
    result = search(access, plan_query(q, [], gateway), "hybrid_rerank", gateway)
    return {
        "files": files_of(result.hits),
        "notices": result.notices,
        "nothing_to_search": result.nothing_to_search,
    }


def files_of(hits: list[Hit]) -> list[dict[str, Any]]:
    """One entry for each document, in order, pointing at its best page."""
    files: dict[Any, dict[str, Any]] = {}
    for hit in hits:
        # The first paragraph only repeats what the document is.
        body = hit.text.split("\n\n", 1)[-1]
        files.setdefault(
            hit.document_id,
            {
                "document_id": hit.document_id,
                "title": hit.title,
                "doc_type": hit.doc_type,
                "page": hit.page_from,
                "excerpt": body[:EXCERPT],
            },
        )
    return list(files.values())
