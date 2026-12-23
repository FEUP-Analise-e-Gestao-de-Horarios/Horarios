"""Unit tests for :mod:`src.exporter.graph_types`.

Only what these value types compute on their own: the slot key a placement gives a
resource, and whether a session's resources changed. Which resources a movement
vacates (what ``ResourceMovement.pairs`` is for) and the wiring of each resource
kind are tested through ``ExportGraph`` in ``test_graph_logic.py``.
"""

import datetime
import uuid

import pytest

from src.exporter.graph_types import ResourceMovement, TimePlacement
from src.projects.projects_db.schemas.weekday import WeekDay

ROOM_1, ROOM_2 = (uuid.UUID(int=number).hex for number in (0x31, 0x32))

# ---------------------------------------------------------------------------
# -- TimePlacement.node
# ---------------------------------------------------------------------------


def test_node_identifies_a_resource_slot_by_plain_weekday_and_week_text() -> None:
    placement = TimePlacement(
        time_slots=(510, 540),
        weekday=WeekDay.MONDAY,
        week=datetime.date(2026, 1, 5),
    )

    assert placement.node(ROOM_1, 540) == (ROOM_1, 540, "monday", "2026-01-05")


def test_week_read_from_the_diff_and_from_a_snapshot_give_the_same_node() -> None:
    # The diff reports the week as stored text, a snapshot carries the date.
    from_diff = TimePlacement(time_slots=(510,), weekday=WeekDay("MONDAY"), week="2026-01-05")
    from_snapshot = TimePlacement(
        time_slots=(510,),
        weekday=WeekDay.MONDAY,
        week=datetime.date(2026, 1, 5),
    )

    assert from_diff.node(ROOM_1, 510) == from_snapshot.node(ROOM_1, 510)


# ---------------------------------------------------------------------------
# -- ResourceMovement.changed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "changed"),
    [
        pytest.param((), (), False, id="none-before-or-after"),
        pytest.param((ROOM_1,), (ROOM_1,), False, id="same-resource"),
        pytest.param((ROOM_1, ROOM_2), (ROOM_2, ROOM_1), False, id="same-resources-reordered"),
        pytest.param((ROOM_1,), (ROOM_2,), True, id="swapped"),
        pytest.param((ROOM_1,), (ROOM_1, ROOM_2), True, id="one-gained"),
        pytest.param((ROOM_1, ROOM_2), (ROOM_1,), True, id="one-dropped"),
        pytest.param((), (ROOM_1,), True, id="first-gained"),
        pytest.param((ROOM_1,), (), True, id="last-dropped"),
    ],
)
def test_resources_changed_when_the_old_and_new_sets_differ(
    old: tuple[str, ...],
    new: tuple[str, ...],
    changed: bool,
) -> None:
    assert ResourceMovement(old=old, new=new).changed is changed
