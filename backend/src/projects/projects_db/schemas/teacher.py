from uuid import UUID

from pydantic import BaseModel

from src.projects.projects_db.schemas.conflict import ResourceConflict


class TeacherStats(BaseModel):
    id: UUID

    number: int
    acronym: str
    name: str

    subjects: int
    classes: int
    sessions: int
    red_blocks: int


class TeacherConflict(ResourceConflict):
    teacher_id: UUID
    teacher_number: int
    teacher_acronym: str
    teacher_name: str
