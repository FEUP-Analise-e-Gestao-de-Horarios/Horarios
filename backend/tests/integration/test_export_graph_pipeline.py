"""Integration tests for ``ExportGraph.from_databases`` against real project databases.

Each test seeds the baseline (``initial``) and current (``general``) SQLite
files, computes the change set the way the endpoint does
(``SessionDAO.get_changes_only`` over the attached baseline) and builds the
modification steps from it. They cover what only real data can show: that the
ids, weekdays, weeks and relation rows reported by the diff line up with the
snapshots loaded from each database. The graph algorithm has its own unit tests
in ``tests/unit/exporter``, and ``test_export_endpoint.py`` pins the complete
JSON of the usual steps.

Ids keep the form each source gives them: 32-character hex where they come from
the raw diff, hyphenated where they come from a loaded row.
"""

import pytest

from src.exporter.graph import ExportGraph
from src.projects.projects_db.dao import DatabaseDiffDAO, SessionDAO
from src.projects.projects_db.paths import general_db, initial_db
from src.projects.projects_db.registry import get_session
from src.projects.projects_db.schemas.weekday import WeekDay
from tests.integration._export_seed import (
    CLASS_A,
    CLASS_B,
    ROOM_A,
    ROOM_A_ROW,
    ROOM_B,
    ROOM_B_ROW,
    SUBJECT_A,
    SUBJECT_B,
    TEACHER_A,
    TEACHER_A_ROW,
    TEACHER_B,
    TEACHER_B_ROW,
    WEEK,
    WEEK_2,
    WEEK_3,
    seed_in_both,
    uid,
)
from tests.integration.conftest import ExportDBs

CLASS_A_ROW = {
    "class_id": CLASS_A.hex,
    "class_code": "1LEIC01",
    "class_shift": 1,
    "subject_id": SUBJECT_A.hex,
    "subject_number": 1,
    "subject_code": "IA001",
    "subject_acronym": "IA",
    "subject_name": "Inteligencia Artificial",
}
CLASS_B_ROW = {**CLASS_A_ROW, "class_id": CLASS_B.hex, "class_code": "1LEIC02", "class_shift": 2}
CLASS_A_WITH_SUBJECT_B_ROW = {
    **CLASS_A_ROW,
    "subject_id": SUBJECT_B.hex,
    "subject_number": 2,
    "subject_code": "ES001",
    "subject_acronym": "ES",
    "subject_name": "Engenharia de Software",
}

# What ``seed_session`` links a session to by default, and a disjoint alternative.
RESOURCES_A = {
    "rooms": (ROOM_A,),
    "teachers": (TEACHER_A,),
    "class_subjects": ((CLASS_A, SUBJECT_A),),
}
RESOURCES_B = {
    "rooms": (ROOM_B,),
    "teachers": (TEACHER_B,),
    "class_subjects": ((CLASS_B, SUBJECT_A),),
}
IN_CLASS_B = {"class_subjects": ((CLASS_B, SUBJECT_A),)}


def _export_steps(dbs: ExportDBs) -> list[dict]:
    """Diff the two databases as the endpoint does and return the steps as JSON."""
    project_id = dbs.project_id
    with (
        get_session(general_db(project_id)) as current,
        get_session(initial_db(project_id)) as baseline,
    ):
        with DatabaseDiffDAO(current).attached_db(initial_db(project_id)) as alias:
            changes = SessionDAO(current).get_changes_only(alias)

        graph = ExportGraph.from_databases(changes, current, baseline)
        return [step.model_dump(mode="json") for step in graph.build_modification_steps()]


def _dependencies(steps: list[dict]) -> list[tuple]:
    """Each step's sessions with what they depend on and why, in step order."""
    return [
        (step["session_ids"], step["dependencies"], step["dependency_conflicts"]) for step in steps
    ]


# ---------------------------------------------------------------------------
# -- No changes
# ---------------------------------------------------------------------------


def test_identical_databases_produce_no_steps(dbs: ExportDBs) -> None:
    seed_in_both(dbs, 1, initial={}, general={})

    assert _export_steps(dbs) == []


def test_sessions_in_only_one_database_produce_no_steps(dbs: ExportDBs) -> None:
    seed_in_both(dbs, 1, initial={}, general=None)
    seed_in_both(dbs, 2, initial=None, general={"start_time": 1000})

    assert _export_steps(dbs) == []


# ---------------------------------------------------------------------------
# -- One changed session
# ---------------------------------------------------------------------------


def test_step_shows_the_session_as_it_was_in_the_baseline(dbs: ExportDBs) -> None:
    session_id = seed_in_both(
        dbs,
        1,
        initial={},
        general={
            "start_time": 1000,
            "duration": 4,
            "rooms": (ROOM_B,),
            "teachers": (TEACHER_B,),
            "class_subjects": ((CLASS_B, SUBJECT_B),),
        },
    )

    (step,) = _export_steps(dbs)

    assert step["session"] == {
        "id": str(session_id),
        "original_block_id": str(uid(201)),
        "start_time": 830,
        "duration": 2,
        "weekday": "monday",
        "week": "2026-01-05",
        "rooms": ["B101"],
        "room_details": [ROOM_A_ROW],
        "teachers": [{"number": 1, "name": "Ada Alpha", "acronym": "AA"}],
        "classes": ["1LEIC01"],
        "subjects": [{"name": "Inteligencia Artificial", "acronym": "IA", "code": "IA001"}],
    }


def test_changed_session_without_resources_still_gets_a_step(dbs: ExportDBs) -> None:
    session_id = seed_in_both(
        dbs,
        1,
        initial={},
        general={"start_time": 1000},
        rooms=(),
        teachers=(),
        class_subjects=(),
    )

    assert _export_steps(dbs) == [
        {
            "type": "move",
            "original_block_id": str(uid(201)),
            "session_ids": [session_id.hex],
            "weeks": ["2026-01-05"],
            "week_range": {"start": "2026-01-05", "end": "2026-01-05", "contiguous": True},
            "applies_to_all_weeks": True,
            "modifications": {"start_time": {"old": 830, "new": 1000}},
            "dependencies": [],
            "dependency_conflicts": {},
            "session": {
                "id": str(session_id),
                "original_block_id": str(uid(201)),
                "start_time": 830,
                "duration": 2,
                "weekday": "monday",
                "week": "2026-01-05",
                "rooms": [],
                "room_details": [],
                "teachers": [],
                "classes": [],
                "subjects": [],
            },
        },
    ]


@pytest.mark.parametrize(
    ("field", "current", "expected"),
    [
        ("rooms", (ROOM_B,), {"added": [ROOM_B_ROW], "removed": [ROOM_A_ROW]}),
        ("teachers", (TEACHER_B,), {"added": [TEACHER_B_ROW], "removed": [TEACHER_A_ROW]}),
        (
            "teachers",
            (TEACHER_A, TEACHER_B),
            {"added": [TEACHER_B_ROW], "removed": []},
        ),
        (
            "class_subjects",
            ((CLASS_B, SUBJECT_A),),
            {"added": [CLASS_B_ROW], "removed": [CLASS_A_ROW]},
        ),
        (
            "class_subjects",
            ((CLASS_A, SUBJECT_B),),
            {"added": [CLASS_A_WITH_SUBJECT_B_ROW], "removed": [CLASS_A_ROW]},
        ),
        ("rooms", (), {"added": [], "removed": [ROOM_A_ROW]}),
    ],
    ids=["room", "teacher", "extra teacher", "class", "subject of the class", "no room"],
)
def test_resource_change_lists_the_rows_added_and_removed(
    dbs: ExportDBs,
    field: str,
    current: tuple,
    expected: dict,
) -> None:
    session_id = seed_in_both(dbs, 1, initial={}, general={field: current})

    (step,) = _export_steps(dbs)

    assert (step["type"], step["session_ids"]) == ("move", [session_id.hex])
    assert step["modifications"] == {field: expected}


# ---------------------------------------------------------------------------
# -- Dependencies between changed sessions
# ---------------------------------------------------------------------------

# In these tests the session that has to go first is the one that would
# otherwise come second (higher id, later class).


@pytest.mark.parametrize(
    ("leaver", "taker"),
    [
        (
            {"initial": {}, "general": {"weekday": WeekDay.TUESDAY}},
            {"initial": {"weekday": WeekDay.WEDNESDAY}, "general": {}},
        ),
        (
            {"initial": {}, "general": {"week": WEEK_2}},
            {"initial": {"week": WEEK_3}, "general": {}},
        ),
        (
            {"initial": {"duration": 4}, "general": {"duration": 2}},
            {"initial": {"start_time": 1400}, "general": {"start_time": 930}},
        ),
    ],
    ids=["another day", "another week", "tail of a shortened session"],
)
def test_session_moving_into_a_slot_another_one_left_depends_on_it(
    dbs: ExportDBs,
    leaver: dict,
    taker: dict,
) -> None:
    # Both sessions use room A and teacher A, but belong to different classes.
    taker_id = seed_in_both(dbs, 1, **taker)
    leaver_id = seed_in_both(dbs, 2, **leaver, **IN_CLASS_B)

    steps = _export_steps(dbs)

    assert _dependencies(steps) == [
        ([leaver_id.hex], [], {}),
        ([taker_id.hex], [leaver_id.hex], {leaver_id.hex: ["room", "teacher"]}),
    ]


@pytest.mark.parametrize(
    ("field", "kind"),
    [("rooms", "room"), ("teachers", "teacher"), ("class_subjects", "class")],
)
def test_session_taking_a_resource_given_up_at_the_same_time_depends_on_it(
    dbs: ExportDBs,
    field: str,
    kind: str,
) -> None:
    # The giver keeps its time and swaps one resource; the taker moves to that
    # time using the resource given up, and shares nothing else with the giver.
    taker_id = seed_in_both(
        dbs,
        1,
        initial={"start_time": 1400},
        general={},
        **{**RESOURCES_B, field: RESOURCES_A[field]},
    )
    giver_id = seed_in_both(dbs, 2, initial={}, general={field: RESOURCES_B[field]})

    steps = _export_steps(dbs)

    assert _dependencies(steps) == [
        ([giver_id.hex], [], {}),
        ([taker_id.hex], [giver_id.hex], {giver_id.hex: [kind]}),
    ]


def test_session_changing_subject_does_not_give_up_its_class(dbs: ExportDBs) -> None:
    # The first session only swaps the subject it teaches to class A. The second
    # one, also of class A, moves to the same time: an overlap for the class, but
    # nothing the first session made room for.
    first = seed_in_both(dbs, 1, initial={}, general={"class_subjects": ((CLASS_A, SUBJECT_B),)})
    second = seed_in_both(
        dbs,
        2,
        initial={"start_time": 1400},
        general={},
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
    )

    steps = _export_steps(dbs)

    assert _dependencies(steps) == [([first.hex], [], {}), ([second.hex], [], {})]


# ---------------------------------------------------------------------------
# -- Exchange or move
# ---------------------------------------------------------------------------


def _types(steps: list[dict]) -> list[tuple]:
    """Each step's type and sessions with what they depend on, in step order."""
    return [(step["type"], step["session_ids"], step["dependencies"]) for step in steps]


def test_sessions_swapping_days_are_an_exchange(dbs: ExportDBs) -> None:
    first = seed_in_both(dbs, 1, initial={}, general={"weekday": WeekDay.TUESDAY})
    second = seed_in_both(dbs, 2, initial={"weekday": WeekDay.TUESDAY}, general={}, **IN_CLASS_B)

    steps = _export_steps(dbs)

    assert _types(steps) == [
        ("exchange", [first.hex], [second.hex]),
        ("exchange", [second.hex], [first.hex]),
    ]


def test_cycle_that_is_not_an_exact_swap_is_two_moves(dbs: ExportDBs) -> None:
    # The second session takes the first one's slot, but the first one ends up
    # half an hour later than where the second one was.
    first = seed_in_both(dbs, 1, initial={"start_time": 830}, general={"start_time": 1030})
    second = seed_in_both(
        dbs,
        2,
        initial={"start_time": 1000},
        general={"start_time": 830},
        **IN_CLASS_B,
    )

    steps = _export_steps(dbs)

    assert _types(steps) == [
        ("move", [first.hex], [second.hex]),
        ("move", [second.hex], [first.hex]),
    ]


def test_recurring_blocks_swapped_in_every_week_are_one_exchange_step_each(
    dbs: ExportDBs,
) -> None:
    # Two blocks of two weeks sharing only room A.
    early = [
        seed_in_both(
            dbs,
            number,
            initial={"start_time": 830},
            general={"start_time": 1000},
            original_block_id=uid(301),
            week=week,
        )
        for number, week in ((1, WEEK), (2, WEEK_2))
    ]
    late = [
        seed_in_both(
            dbs,
            number,
            initial={"start_time": 1000},
            general={"start_time": 830},
            original_block_id=uid(302),
            week=week,
            teachers=(TEACHER_B,),
            **IN_CLASS_B,
        )
        for number, week in ((11, WEEK), (12, WEEK_2))
    ]
    early_ids = [session_id.hex for session_id in early]
    late_ids = [session_id.hex for session_id in late]

    steps = _export_steps(dbs)

    assert [
        (
            step["type"],
            step["original_block_id"],
            step["session_ids"],
            step["weeks"],
            step["applies_to_all_weeks"],
            step["dependencies"],
            step["dependency_conflicts"],
        )
        for step in steps
    ] == [
        (
            "exchange",
            str(uid(301)),
            early_ids,
            ["2026-01-05", "2026-01-12"],
            True,
            late_ids,
            {late_ids[0]: ["room"], late_ids[1]: ["room"]},
        ),
        (
            "exchange",
            str(uid(302)),
            late_ids,
            ["2026-01-05", "2026-01-12"],
            True,
            early_ids,
            {early_ids[0]: ["room"], early_ids[1]: ["room"]},
        ),
    ]


# ---------------------------------------------------------------------------
# -- Recurring blocks
# ---------------------------------------------------------------------------


def _seed_block(dbs: ExportDBs, weeks: dict[int, tuple]) -> None:
    """Seed block 300: per session number, its week and its (initial, general) values."""
    for number, (week, initial, general) in weeks.items():
        seed_in_both(
            dbs,
            number,
            initial=initial,
            general=general,
            original_block_id=uid(300),
            week=week,
        )


def test_block_moved_in_some_weeks_lists_only_those_weeks(dbs: ExportDBs) -> None:
    # The session ids run against the weeks.
    _seed_block(
        dbs,
        {
            3: (WEEK, {}, {"start_time": 1000}),
            2: (WEEK_2, {}, {}),
            1: (WEEK_3, {}, {"start_time": 1000}),
        },
    )

    (step,) = _export_steps(dbs)

    assert step["session_ids"] == [uid(103).hex, uid(101).hex]
    assert step["weeks"] == ["2026-01-05", "2026-01-19"]
    assert step["week_range"] == {"start": "2026-01-05", "end": "2026-01-19", "contiguous": False}
    assert step["applies_to_all_weeks"] is False
    assert (step["session"]["id"], step["session"]["week"]) == (str(uid(103)), "2026-01-05")


def test_block_changing_room_in_every_week_is_one_step(dbs: ExportDBs) -> None:
    _seed_block(
        dbs,
        {
            1: (WEEK, {}, {"rooms": (ROOM_B,)}),
            2: (WEEK_2, {}, {"rooms": (ROOM_B,)}),
        },
    )

    (step,) = _export_steps(dbs)

    assert step["session_ids"] == [uid(101).hex, uid(102).hex]
    assert step["modifications"] == {"rooms": {"added": [ROOM_B_ROW], "removed": [ROOM_A_ROW]}}
    assert step["applies_to_all_weeks"] is True


def test_weeks_of_a_block_changed_differently_are_separate_steps(dbs: ExportDBs) -> None:
    _seed_block(
        dbs,
        {
            1: (WEEK, {}, {"start_time": 1000}),
            2: (WEEK_2, {}, {"start_time": 1400}),
        },
    )

    steps = _export_steps(dbs)

    assert [
        (
            step["session_ids"],
            step["weeks"],
            step["modifications"],
            step["applies_to_all_weeks"],
        )
        for step in steps
    ] == [
        ([uid(101).hex], ["2026-01-05"], {"start_time": {"old": 830, "new": 1000}}, False),
        ([uid(102).hex], ["2026-01-12"], {"start_time": {"old": 830, "new": 1400}}, False),
    ]


def test_week_dropped_from_the_block_still_counts_as_one_of_its_weeks(dbs: ExportDBs) -> None:
    _seed_block(
        dbs,
        {
            1: (WEEK, {}, {"start_time": 1000}),
            2: (WEEK_2, {}, None),
        },
    )

    (step,) = _export_steps(dbs)

    assert (step["session_ids"], step["weeks"]) == ([uid(101).hex], ["2026-01-05"])
    assert step["applies_to_all_weeks"] is False


def test_week_added_to_the_block_is_not_one_of_its_original_weeks(dbs: ExportDBs) -> None:
    _seed_block(
        dbs,
        {
            1: (WEEK, {}, {"start_time": 1000}),
            2: (WEEK_2, None, {}),
        },
    )

    (step,) = _export_steps(dbs)

    assert (step["session_ids"], step["weeks"]) == ([uid(101).hex], ["2026-01-05"])
    assert step["applies_to_all_weeks"] is True
