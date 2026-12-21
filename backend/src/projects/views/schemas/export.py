"""Request and response schemas for the exporter endpoints."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from src.exporter.schemas import PayloadFormat
from src.projects.views.schemas.shared import RedBlockBase
from src.projects.views.schemas.week_blocks import WeekBlock


# -- Export ------------------------------------------------------------
class ExportRequest(BaseModel):
    payload_format: PayloadFormat = "compact"


# -- Checklist ---------------------------------------------------------
class SetExportChecklistItemRequest(BaseModel):
    item_key: str
    checked: bool


class ExportChecklistResponse(BaseModel):
    checked_item_keys: list[str]


# -- Session context ---------------------------------------------------
class ExportSessionContextQueryParams(BaseModel):
    """Which added or removed session to give context for.

    A removed session only exists in the baseline timetable, so `change`
    decides which database the timetables are read from.
    """

    change: Literal["added", "removed"]
    class_ids: list[UUID] = Field(default_factory=list)
    room_ids: list[UUID] = Field(default_factory=list)
    teacher_ids: list[UUID] = Field(default_factory=list)


class ExportSessionContextResource(BaseModel):
    id: UUID
    kind: Literal["class", "room", "teacher"]
    title: str
    subtitle: str
    blocks: list[WeekBlock]
    red_blocks: list[RedBlockBase]


class ExportSessionContextResponse(BaseModel):
    classes: list[ExportSessionContextResource]
    rooms: list[ExportSessionContextResource]
    teachers: list[ExportSessionContextResource]
