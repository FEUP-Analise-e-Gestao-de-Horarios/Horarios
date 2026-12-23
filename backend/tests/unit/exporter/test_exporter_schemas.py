"""Unit tests for :mod:`src.exporter.schemas`.

The models are the JSON contract of the export endpoint. These tests cover what they
do beyond declaring fields: ids, dates and weekdays become text while a missing value
stays null, a column change keeps the values of the diff as they are, modifications
list only the fields that changed, unknown fields are kept, and a step is either a
move or an exchange. The complete JSON of a step built by the exporter is asserted
in ``test_graph_logic.py``.
"""

import datetime
import uuid
from typing import Any

import pytest
from pydantic import ValidationError

from src.exporter.schemas import (
    ExportColumnChange,
    ExportModificationStep,
    ExportRoomRelationChange,
    ExportSessionModifications,
    ExportSessionSnapshot,
)
from src.projects.projects_db.schemas.weekday import WeekDay

SESSION_ID = uuid.UUID(int=0x64).hex
BLOCK_ID = uuid.UUID(int=0xC8).hex
ROOM_ROW = {
    "room_id": uuid.UUID(int=0x1E).hex,
    "room_name": "B101",
    "room_type": None,
    "room_size": None,
    "room_seats": None,
}


def step(step_type: object) -> dict[str, Any]:
    """A step of the given type, as the exporter hands it to the schema."""
    return {
        "type": step_type,
        "original_block_id": BLOCK_ID,
        "session_ids": [SESSION_ID],
        "weeks": ["2026-01-05"],
        "week_range": {"start": "2026-01-05", "end": "2026-01-05", "contiguous": True},
        "modifications": {"start_time": {"old": 830, "new": 1000}},
        "dependencies": [],
        "session": {
            "id": SESSION_ID,
            "start_time": 830,
            "duration": 2,
            "weekday": "monday",
            "week": "2026-01-05",
        },
    }


# ---------------------------------------------------------------------------
# -- Text coercion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value", "text"),
    [
        pytest.param("id", uuid.UUID(SESSION_ID), "00000000-0000-0000-0000-000000000064", id="id"),
        pytest.param(
            "original_block_id",
            uuid.UUID(BLOCK_ID),
            "00000000-0000-0000-0000-0000000000c8",
            id="optional-id",
        ),
        pytest.param("weekday", WeekDay.TUESDAY, "tuesday", id="weekday"),
        pytest.param("week", datetime.date(2026, 1, 12), "2026-01-12", id="date"),
        pytest.param("original_block_id", None, None, id="optional-id-missing"),
    ],
)
def test_session_snapshot_takes_database_values_as_text(
    field: str,
    value: object,
    text: str | None,
) -> None:
    snapshot = ExportSessionSnapshot.model_validate(
        {
            "id": SESSION_ID,
            "start_time": 830,
            "duration": 2,
            "weekday": "monday",
            "week": "2026-01-05",
            field: value,
        },
    )

    assert getattr(snapshot, field) == text


def test_optional_text_field_keeps_a_missing_value_null() -> None:
    # A room stored without type, size or seats.
    room = ExportRoomRelationChange.model_validate(ROOM_ROW)

    assert room.model_dump(mode="json") == ROOM_ROW


# ---------------------------------------------------------------------------
# -- Column changes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param(830, 1000, id="time"),
        pytest.param("T", "TP", id="type"),
        pytest.param("2026-01-05", "2026-01-12", id="iso-week-text"),
        pytest.param(BLOCK_ID, SESSION_ID, id="hex-id-text"),
    ],
)
def test_column_change_keeps_the_values_of_the_diff_as_they_are(old: object, new: object) -> None:
    dumped = ExportColumnChange.model_validate({"old": old, "new": new}).model_dump()

    assert dumped == {"old": old, "new": new}
    assert (type(dumped["old"]), type(dumped["new"])) == (type(old), type(new))


# ---------------------------------------------------------------------------
# -- Modifications
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["python", "json"])
def test_modifications_list_only_the_fields_that_changed(mode: str) -> None:
    changes = {
        "start_time": {"old": 830, "new": 1000},
        "rooms": {"added": [ROOM_ROW], "removed": []},
    }

    assert ExportSessionModifications.model_validate(changes).model_dump(mode=mode) == changes


@pytest.mark.parametrize("mode", ["python", "json"])
def test_modifications_inside_a_step_list_only_the_fields_that_changed(mode: str) -> None:
    dumped = ExportModificationStep.model_validate(step("move")).model_dump(mode=mode)

    assert dumped["modifications"] == {"start_time": {"old": 830, "new": 1000}}


def test_modifications_without_changes_are_empty() -> None:
    assert ExportSessionModifications.model_validate({}).model_dump(mode="json") == {}


def test_modifications_keep_fields_the_schema_does_not_declare() -> None:
    changes = {
        "duration": {"old": 2, "new": 4},
        "capacity": {"old": 30, "new": 40},
    }

    assert ExportSessionModifications.model_validate(changes).model_dump(mode="json") == changes


# ---------------------------------------------------------------------------
# -- Session snapshot
# ---------------------------------------------------------------------------


def test_session_snapshot_keeps_fields_the_schema_does_not_declare() -> None:
    snapshot = ExportSessionSnapshot.model_validate(
        {
            "id": SESSION_ID,
            "start_time": 830,
            "duration": 2,
            "weekday": "monday",
            "week": "2026-01-05",
            "type": "TP",
        },
    )

    assert snapshot.model_dump(mode="json") == {
        "id": SESSION_ID,
        "original_block_id": None,
        "start_time": 830,
        "duration": 2,
        "weekday": "monday",
        "week": "2026-01-05",
        "rooms": [],
        "room_details": [],
        "teachers": [],
        "classes": [],
        "subjects": [],
        "type": "TP",
    }


# ---------------------------------------------------------------------------
# -- Step type
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("step_type", ["move", "exchange"])
def test_step_is_a_move_or_an_exchange(step_type: str) -> None:
    assert ExportModificationStep.model_validate(step(step_type)).type == step_type


@pytest.mark.parametrize("step_type", ["swap", "MOVE", "", None])
def test_step_of_any_other_type_is_rejected(step_type: object) -> None:
    with pytest.raises(ValidationError) as error:
        ExportModificationStep.model_validate(step(step_type))

    assert [issue["loc"] for issue in error.value.errors()] == [("type",)]
