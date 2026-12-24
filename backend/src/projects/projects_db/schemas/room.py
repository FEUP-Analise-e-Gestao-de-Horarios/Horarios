from uuid import UUID

from pydantic import BaseModel

from src.projects.projects_db.schemas.conflict import ResourceConflict


class RoomStats(BaseModel):
    id: UUID

    name: str
    type: str | None
    size: str | None
    seats: str | None

    sessions: int
    red_blocks: int


class RoomConflict(ResourceConflict):
    room_id: UUID
    room_name: str
