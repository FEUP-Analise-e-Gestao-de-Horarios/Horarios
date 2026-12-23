"""Unit tests for :mod:`src.exporter.graph_types`.

Only what these value types compute on their own: the slot key a placement gives a
resource. Which resources a session vacates and the wiring of each resource kind
are tested through ``ExportGraph`` in ``test_graph_logic.py``.
"""

import datetime
import uuid

from src.exporter.graph_types import TimePlacement
from src.projects.projects_db.schemas.weekday import WeekDay

ROOM_1 = uuid.UUID(int=0x31).hex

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
    from_diff = TimePlacement(time_slots=(510,), weekday=WeekDay.MONDAY, week="2026-01-05")
    from_snapshot = TimePlacement(
        time_slots=(510,),
        weekday=WeekDay.MONDAY,
        week=datetime.date(2026, 1, 5),
    )

    assert from_diff.node(ROOM_1, 510) == from_snapshot.node(ROOM_1, 510)
