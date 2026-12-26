import json
import logging
from collections.abc import Iterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints

from app.access import CurrentAccess, OwnerAccess
from app.answer import records
from app.answer.service import Event, answer_question
from app.auth.rate_limit import limit
from app.folders.service import NotFound
from app.providers.gateway import gateway_for
from app.search.query_plan import MAX_QUESTION
from app.text import STORABLE

log = logging.getLogger("app.answer")

router = APIRouter(tags=["answers"])

QUESTIONS_PER_MINUTE = 20

Limit = Annotated[int, Query(ge=1, le=200)]


class Question(BaseModel):
    question: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=MAX_QUESTION, pattern=STORABLE
        ),
    ]
    conversation_id: UUID | None = None


@router.post("/ask")
def ask(body: Question, access: CurrentAccess) -> StreamingResponse:
    limit(f"ask:{access.user_id}", QUESTIONS_PER_MINUTE, 60)
    try:
        events = answer_question(
            access, body.conversation_id, body.question, gateway_for(access.data_class)
        )
    except NotFound:
        raise HTTPException(404, "Conversation not found.") from None
    # Without these, a proxy may hold the pieces back and send them all at once.
    headers = {"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"}
    return StreamingResponse(_stream(events), media_type="text/event-stream", headers=headers)


def _stream(events: Iterator[Event]) -> Iterator[str]:
    try:
        for event in events:
            data = json.dumps(jsonable_encoder(event.data), ensure_ascii=False)
            yield f"event: {event.name}\ndata: {data}\n\n"
    except Exception as error:
        # The reply has already started, so the problem has to be sent as part of it.
        log.error("answer failed: %s", type(error).__name__)
        data = json.dumps({"message": "Something went wrong. Please try again."})
        yield f"event: error\ndata: {data}\n\n"


@router.get("/conversations")
def list_conversations(access: CurrentAccess, limit: Limit = 50) -> list[dict[str, Any]]:
    return records.list_conversations(access, limit)


@router.get("/conversations/{conversation_id}")
def read_conversation(conversation_id: UUID, access: CurrentAccess) -> dict[str, Any]:
    try:
        return records.get_conversation(access, conversation_id)
    except NotFound:
        raise HTTPException(404, "Conversation not found.") from None


@router.get("/traces")
def list_traces(access: OwnerAccess, limit: Limit = 50) -> list[dict[str, Any]]:
    return records.list_traces(access, limit)


@router.get("/traces/{trace_id}")
def read_trace(trace_id: UUID, access: OwnerAccess) -> dict[str, Any]:
    try:
        return records.get_trace(access, trace_id)
    except NotFound:
        raise HTTPException(404, "Answer record not found.") from None
