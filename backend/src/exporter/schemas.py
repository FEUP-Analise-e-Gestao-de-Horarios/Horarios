from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    SerializerFunctionWrapHandler,
    model_serializer,
)

from src.projects.projects_db.schemas.class_ import ClassConflict
from src.projects.projects_db.schemas.room import RoomConflict
from src.projects.projects_db.schemas.teacher import TeacherConflict

type ExportPrimitive = str | int | float | bool | date | UUID | None
type ExportJsonValue = ExportPrimitive | list[ExportJsonValue] | dict[str, ExportJsonValue]


def stringify_export_value(value: ExportPrimitive) -> str:
    """Coerce scalar exporter values to strings for JSON-facing id/date fields."""
    return str(value)


def stringify_optional_export_value(value: ExportPrimitive) -> str | None:
    """Coerce optional scalar exporter values to strings while preserving nulls."""
    return None if value is None else str(value)


type ExportString = Annotated[str, BeforeValidator(stringify_export_value)]
type ExportOptionalString = Annotated[str | None, BeforeValidator(stringify_optional_export_value)]


class ExportAddedRemovedRecords[T](BaseModel):
    """Generic added/removed bucket used for sessions and relation diffs."""

    added: list[T] = []
    removed: list[T] = []


class ExportRoomRelationChange(BaseModel):
    """Expanded room relation row embedded in modification diffs."""

    room_id: ExportString
    room_name: ExportOptionalString = None
    room_type: ExportOptionalString = None
    room_size: ExportOptionalString = None
    room_seats: ExportOptionalString = None


class ExportTeacherRelationChange(BaseModel):
    """Expanded teacher relation row embedded in modification diffs."""

    teacher_id: ExportString
    teacher_number: int | None = None
    teacher_acronym: ExportOptionalString = None
    teacher_name: ExportOptionalString = None


class ExportClassSubjectRelationChange(BaseModel):
    """Expanded class-subject relation row embedded in modification diffs."""

    class_id: ExportString
    class_code: ExportOptionalString = None
    class_shift: int | None = None
    subject_id: ExportString
    subject_number: int | None = None
    subject_code: ExportOptionalString = None
    subject_acronym: ExportOptionalString = None
    subject_name: ExportOptionalString = None


class ExportColumnChange(BaseModel):
    """Old/new value pair for a modified scalar session column."""

    old: ExportJsonValue
    new: ExportJsonValue


class ExportSessionModifications(BaseModel):
    """Field-level modifications for one exported session or recurring group."""

    model_config = ConfigDict(extra="allow")

    start_time: ExportColumnChange | None = None
    duration: ExportColumnChange | None = None
    weekday: ExportColumnChange | None = None
    week: ExportColumnChange | None = None
    type: ExportColumnChange | None = None
    original_block_id: ExportColumnChange | None = None
    rooms: ExportAddedRemovedRecords[ExportRoomRelationChange] | None = None
    teachers: ExportAddedRemovedRecords[ExportTeacherRelationChange] | None = None
    class_subjects: ExportAddedRemovedRecords[ExportClassSubjectRelationChange] | None = None

    @model_serializer(mode="wrap")
    def _omit_unchanged_fields(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, ExportJsonValue]:
        """List only the fields that changed, instead of a null for each one that did not."""
        return {field: change for field, change in handler(self).items() if change is not None}


class ExportTeacherSnapshot(BaseModel):
    """Teacher details shown in the expanded session snapshot."""

    number: int
    name: ExportString
    acronym: ExportString


class ExportSubjectSnapshot(BaseModel):
    """Subject details shown in the expanded session snapshot."""

    name: ExportString
    acronym: ExportOptionalString = None
    code: ExportString


class ExportSessionRecord(BaseModel):
    """Session row shown in the added/removed exporter section."""

    id: ExportString
    original_block_id: ExportOptionalString = None
    start_time: int | None = None
    duration: int | None = None
    weekday: ExportOptionalString = None
    week: ExportOptionalString = None
    type: ExportOptionalString = None
    room_ids: list[ExportString] = []
    rooms: list[ExportString] = []
    room_details: list[ExportRoomRelationChange] = []
    teacher_ids: list[ExportString] = []
    teachers: list[ExportTeacherSnapshot] = []
    teacher_details: list[ExportTeacherRelationChange] = []
    class_ids: list[ExportString] = []
    classes: list[ExportString] = []
    subject_ids: list[ExportString] = []
    subjects: list[ExportSubjectSnapshot] = []


class ExportSessionSnapshot(BaseModel):
    """Public session snapshot attached to an expanded modification step."""

    model_config = ConfigDict(extra="allow")

    id: ExportString
    original_block_id: ExportOptionalString = None
    start_time: int
    duration: int
    weekday: ExportString
    week: ExportString
    rooms: list[ExportString] = []
    room_details: list[ExportRoomRelationChange] = []
    teachers: list[ExportTeacherSnapshot] = []
    classes: list[ExportString] = []
    subjects: list[ExportSubjectSnapshot] = []


class ExportWeekRange(BaseModel):
    """Display-friendly range metadata for recurring-week grouped steps."""

    start: ExportOptionalString
    end: ExportOptionalString
    contiguous: bool


class ExportModificationStep(BaseModel):
    """Expanded exporter instruction describing a move or exchange step."""

    type: Literal["move", "exchange"]
    original_block_id: ExportString
    session_ids: list[ExportString]
    weeks: list[ExportString]
    week_range: ExportWeekRange
    applies_to_all_weeks: bool | None = None
    modifications: ExportSessionModifications
    dependencies: list[ExportString]
    session: ExportSessionSnapshot
    dependency_conflicts: dict[str, list[str]] = {}


class ProjectExportPayload(BaseModel):
    """Exporter payload returned by the export endpoint."""

    added_removed_sessions: ExportAddedRemovedRecords[ExportSessionRecord]
    rooms_conflicts: list[RoomConflict] = []
    teacher_conflicts: list[TeacherConflict] = []
    classes_conflicts: list[ClassConflict] = []
    modification_steps: list[ExportModificationStep] = []
    checked_item_keys: list[ExportString] = []
