from uuid import UUID

from pydantic import BaseModel

from src.projects.projects_db.schemas.conflict import ResourceConflict


class ClassStats(BaseModel):
    id: UUID
    year_id: UUID

    code: str
    shift: int

    sessions: int


class ClassConflict(ResourceConflict):
    class_id: UUID
    class_code: str
