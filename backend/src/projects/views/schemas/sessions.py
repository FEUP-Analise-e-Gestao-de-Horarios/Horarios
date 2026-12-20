"""Response schemas for the Session entity."""

import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from src.projects.projects_db.schemas.weekday import WeekDay
from src.projects.views.schemas.week_blocks import WeekBlock


# -- Query params ------------------------------------------------------
class SessionsQueryParams(BaseModel):
    year_id: UUID
    subject_ids: list[UUID] = Field(default_factory=list)
    class_ids: list[UUID] = Field(default_factory=list)
    weekdays: list[WeekDay] = Field(default_factory=list)


# -- Sessions list -----------------------------------------------------
class SessionsResponse(BaseModel):
    blocks: list[WeekBlock]


# -- Update -------------------------------------------------------------
class SessionPatchRequest(BaseModel):
    """PATCH body for a single session. Omitted fields are left unchanged.

    `weeks`, when given, fans the same change out to every session sharing
    the target's `original_block_id` whose `week` is in this list (plus the
    target itself) — moving a recurring class only for the weeks currently
    selected/filtered in the UI, rather than every week it has ever run.
    Omitted or empty means "just this one session".
    """

    weekday: WeekDay | None = None
    start_time: int | None = Field(default=None, ge=0, le=2359)
    duration: int | None = Field(default=None, ge=1)
    teacher_ids: list[UUID] | None = None
    room_ids: list[UUID] | None = None
    class_ids: list[UUID] | None = None
    subject_ids: list[UUID] | None = None
    weeks: list[datetime.date] = Field(default_factory=list)

    @field_validator("teacher_ids", "room_ids", "class_ids", "subject_ids", "weeks")
    @classmethod
    def drop_duplicates[T](cls, v: list[T] | None) -> list[T] | None:
        """Keep the first of each repeated value, preserving order.

        A repeated id asks for the same link twice — harmless, but it would
        otherwise reach the junction-table insert as a duplicate row.
        """
        return None if v is None else list(dict.fromkeys(v))
