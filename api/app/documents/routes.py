from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Request, Response
from fastapi.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.access import CurrentAccess
from app.auth.rate_limit import limit
from app.documents import service
from app.folders.service import NotFound
from app.ingest.sniff import UnreadableFile

router = APIRouter(prefix="/documents", tags=["documents"])

UPLOADS_PER_WINDOW, UPLOAD_WINDOW = 200, 3600
NOT_FOUND = "Document not found."
# If a stored file is ever opened as a page, it can run nothing and load nothing.
STORED_FILE_HEADERS = {"Content-Security-Policy": "sandbox; default-src 'none'"}

PageNumber = Annotated[int, Path(ge=1, le=10_000)]


@router.post("", status_code=202)
async def upload(request: Request, access: CurrentAccess) -> dict[str, UUID]:
    """The form is read here, not declared above, so nobody can send a file before signing in."""
    await run_in_threadpool(limit, f"upload:{access.user_id}", UPLOADS_PER_WINDOW, UPLOAD_WINDOW)
    async with request.form(max_files=1, max_fields=1) as form:
        file, folder = form.get("file"), form.get("folder_id")
        if not isinstance(file, UploadFile) or not isinstance(folder, str):
            raise HTTPException(422, "Choose a folder and a file.")
        try:
            folder_id = UUID(folder)
        except ValueError:
            raise HTTPException(422, "Choose a folder and a file.") from None
        name, data = file.filename or "", await file.read()
    if len(data) > service.MAX_FILE_BYTES:
        raise HTTPException(413, "This file is larger than 25 MB.")
    try:
        return {"id": await run_in_threadpool(service.upload, access, folder_id, name, data)}
    except NotFound:
        raise HTTPException(404, "Folder not found.") from None
    except UnreadableFile as error:
        raise HTTPException(422, error.user_message) from None
    except service.Duplicate as error:
        detail = f"This file is already in the folder, as {error.title}."
        raise HTTPException(409, detail) from None


@router.get("")
def list_documents(access: CurrentAccess, folder_id: UUID | None = None) -> list[dict[str, Any]]:
    try:
        return service.list_documents(access, folder_id)
    except NotFound:
        raise HTTPException(404, "Folder not found.") from None


@router.get("/{document_id}")
def read_document(document_id: UUID, access: CurrentAccess) -> dict[str, Any]:
    try:
        return service.get_document(access, document_id)
    except NotFound:
        raise HTTPException(404, NOT_FOUND) from None


@router.get("/{document_id}/file")
def download(document_id: UUID, access: CurrentAccess) -> Response:
    try:
        title, data = service.open_file(access, document_id)
    except NotFound:
        raise HTTPException(404, NOT_FOUND) from None
    disposition = f"attachment; filename*=UTF-8''{quote(title, safe='')}"
    headers = STORED_FILE_HEADERS | {"Content-Disposition": disposition}
    return Response(data, media_type="application/octet-stream", headers=headers)


@router.get("/{document_id}/pages/{number}")
def read_page(document_id: UUID, number: PageNumber, access: CurrentAccess) -> dict[str, Any]:
    try:
        return service.open_page(access, document_id, number)
    except NotFound:
        raise HTTPException(404, "Page not found.") from None


@router.get("/{document_id}/pages/{number}/image")
def read_page_image(document_id: UUID, number: PageNumber, access: CurrentAccess) -> Response:
    try:
        data = service.open_page_image(access, document_id, number)
    except NotFound:
        raise HTTPException(404, "Page not found.") from None
    return Response(data, media_type="image/png", headers=STORED_FILE_HEADERS)


@router.post("/{document_id}/retry", status_code=202)
def retry(document_id: UUID, access: CurrentAccess) -> None:
    try:
        service.retry(access, document_id)
    except NotFound:
        raise HTTPException(404, NOT_FOUND) from None
    except service.NotFailed:
        raise HTTPException(409, "Only a failed document can be tried again.") from None


@router.delete("/{document_id}", status_code=204)
def delete(document_id: UUID, access: CurrentAccess) -> None:
    try:
        service.delete(access, document_id)
    except NotFound:
        raise HTTPException(404, NOT_FOUND) from None
    except service.NotAllowed:
        detail = "Only the owner or the person who uploaded this can delete it."
        raise HTTPException(403, detail) from None
    except service.NotDeleted:
        detail = "This document couldn't be deleted. Please try again."
        raise HTTPException(503, detail) from None
