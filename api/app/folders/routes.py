from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from app.access import CurrentAccess, OwnerAccess
from app.folders import service
from app.text import STORABLE

router = APIRouter(tags=["folders"])


class NewFolder(BaseModel):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=STORABLE)
    ]


class AccessList(BaseModel):
    user_ids: Annotated[set[UUID], Field(max_length=500)]


@router.get("/folders")
def list_folders(access: CurrentAccess) -> list[dict[str, Any]]:
    return service.list_folders(access)


@router.post("/folders", status_code=201)
def create_folder(body: NewFolder, access: OwnerAccess) -> dict[str, UUID]:
    try:
        return {"id": service.create_folder(access, body.name)}
    except service.FolderNameTaken as error:
        raise HTTPException(409, "A folder with this name already exists.") from error


@router.put("/folders/{folder_id}/access", status_code=204)
def set_access(folder_id: UUID, body: AccessList, access: OwnerAccess) -> None:
    try:
        service.set_access(access, folder_id, body.user_ids)
    except service.NotFound as error:
        raise HTTPException(404, "Folder or person not found.") from error


@router.get("/users")
def list_people(access: OwnerAccess) -> list[dict[str, Any]]:
    return service.list_people(access)
