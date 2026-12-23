"""Integration tests for the two session diff queries behind the exporter.

``SessionDAO.get_added_removed_records`` and ``SessionDAO.get_changes_only``
compare the current (general) database with the baseline (initial) one. They
are called here the way ``ProjectExportView`` calls them: on a fresh session of
the general database, inside one ``attached_db`` block.

Their results feed ``ExportGraph`` and ``ProjectExportPayload``, so the shapes
are pinned exactly. Ids are the 32-character lowercase hex strings SQLite
stores. Weekdays are the enum value (``"monday"``), not the name SQLite stores
(``"MONDAY"``), both in a changed ``weekday`` and in an added or removed session.
Weeks are ISO date strings in both.
"""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.orm import Session as DBSession

from src.projects.projects_db.dao import DatabaseDiffDAO, SessionDAO
from src.projects.projects_db.dao.database_diff_dao import AddedRemovedRecords, ChangedRecords
from src.projects.projects_db.models import Year
from src.projects.projects_db.paths import general_db, initial_db
from src.projects.projects_db.registry import get_session
from src.projects.projects_db.schemas.weekday import WeekDay
from tests.factories import make_class, make_room, make_subject, make_teacher, make_year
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
    YEAR_ID,
    seed_session,
    uid,
)

# A third room, teacher, class and subject. Each has the highest id of its kind
# but a name that sorts before the last of the reference ones.
ROOM_C = uid(32)
TEACHER_C = uid(42)
CLASS_C = uid(22)
SUBJECT_C = uid(12)

# The relation rows of the reference data, as the queries expand them.
ROOM_C_ROW = {
    "room_id": ROOM_C.hex,
    "room_name": "A001",
    "room_type": "Lab",
    "room_size": "Pequenas",
    "room_seats": "24",
}
TEACHER_C_ROW = {
    "teacher_id": TEACHER_C.hex,
    "teacher_number": 3,
    "teacher_acronym": "AB",
    "teacher_name": "Carla Gama",
}
CLASS_A_PART = {"class_id": CLASS_A.hex, "class_code": "1LEIC01", "class_shift": 1}
CLASS_B_PART = {"class_id": CLASS_B.hex, "class_code": "1LEIC02", "class_shift": 2}
SUBJECT_A_PART = {
    "subject_id": SUBJECT_A.hex,
    "subject_number": 1,
    "subject_code": "IA001",
    "subject_acronym": "IA",
    "subject_name": "Inteligencia Artificial",
}
SUBJECT_B_PART = {
    "subject_id": SUBJECT_B.hex,
    "subject_number": 2,
    "subject_code": "ES001",
    "subject_acronym": "ES",
    "subject_name": "Engenharia de Software",
}
NOTHING = {"added": [], "removed": []}

# The lists of an added or removed session record, per kind of resource.
ROOM_LISTS = ("room_ids", "rooms", "room_details")
TEACHER_LISTS = ("teacher_ids", "teachers", "teacher_details")
CLASS_LISTS = ("class_ids", "classes", "subject_ids", "subjects")


def _diff(project_id: int) -> tuple[AddedRemovedRecords, ChangedRecords]:
    """Run both queries the way ``ProjectExportView`` does."""
    with get_session(general_db(project_id)) as session:
        dao = SessionDAO(session)
        with DatabaseDiffDAO(session).attached_db(initial_db(project_id)) as alias:
            added_removed = dao.get_added_removed_records(alias)
            changes = dao.get_changes_only(alias)
    return added_removed, changes


def _changes(dbs) -> ChangedRecords:
    return _diff(dbs.project_id)[1]


def _added_removed(dbs) -> AddedRemovedRecords:
    return _diff(dbs.project_id)[0]


def _seed(db: DBSession, number: int, **fields: Any) -> None:
    """Seed session ``number``: Monday 08:30 in block ``number + 1000``, room, teacher, class A."""
    defaults = {"start_time": 830, "original_block_id": uid(number + 1000)}
    seed_session(db, session_id=uid(number), **(defaults | fields))


def _seed_both(
    dbs,
    number: int,
    initial: dict[str, Any] | None = None,
    general: dict[str, Any] | None = None,
) -> str:
    """Seed session ``number`` in both databases; return its id as the diff reports it.

    ``initial`` and ``general`` override the fields of the baseline and current copy.
    """
    _seed(dbs.initial, number, **(initial or {}))
    _seed(dbs.general, number, **(general or {}))
    return uid(number).hex


def _seed_third_of_each(db: DBSession) -> None:
    year = db.get(Year, YEAR_ID)
    make_room(db, id=ROOM_C, name="A001", type="Lab", size="Pequenas", seats="24", commit=False)
    make_teacher(db, id=TEACHER_C, number=3, acronym="AB", name="Carla Gama", commit=False)
    make_class(db, year=year, id=CLASS_C, code="1LEIC00", shift=3, commit=False)
    make_subject(
        db,
        year=year,
        id=SUBJECT_C,
        number=3,
        code="BD001",
        acronym="BD",
        name="Bases de Dados",
        commit=False,
    )
    db.commit()


def _record(number: int, **overrides: Any) -> dict[str, Any]:
    """The export record of session ``number`` as ``_seed`` creates it, plus overrides."""
    return {
        "id": uid(number).hex,
        "original_block_id": uid(number + 1000).hex,
        "week": "2026-01-05",
        "weekday": "monday",
        "start_time": 830,
        "duration": 2,
        "type": "T",
        "room_ids": [ROOM_A.hex],
        "rooms": ["B101"],
        "room_details": [ROOM_A_ROW],
        "teacher_ids": [TEACHER_A.hex],
        "teachers": [{"number": 1, "acronym": "AA", "name": "Ada Alpha"}],
        "teacher_details": [TEACHER_A_ROW],
        "class_ids": [CLASS_A.hex],
        "classes": ["1LEIC01"],
        "subject_ids": [SUBJECT_A.hex],
        "subjects": [{"name": "Inteligencia Artificial", "acronym": "IA", "code": "IA001"}],
    } | overrides


def _by_id(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows sorted by their ids: neither query promises an order between rows."""
    return sorted(
        rows,
        key=lambda row: [
            row[key] for key in ("id", "room_id", "teacher_id", "class_id") if key in row
        ],
    )


# ---------------------------------------------------------------------------
# -- get_changes_only: session columns
# ---------------------------------------------------------------------------


def test_identical_databases_have_no_changes(dbs) -> None:
    _seed_both(dbs, 100)
    several = {
        "start_time": 1030,
        "rooms": (ROOM_A, ROOM_B),
        "teachers": (TEACHER_A, TEACHER_B),
        "class_subjects": ((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_A)),
    }
    _seed_both(dbs, 101, several, several)

    assert _changes(dbs) == {}


def test_empty_databases_have_no_changes(export_dbs) -> None:
    assert _changes(export_dbs) == {}


@pytest.mark.parametrize(
    ("initial", "general", "change"),
    [
        pytest.param(
            {"start_time": 830},
            {"start_time": 1000},
            {"start_time": {"old": 830, "new": 1000}},
            id="start_time",
        ),
        pytest.param(
            {"duration": 2},
            {"duration": 3},
            {"duration": {"old": 2, "new": 3}},
            id="duration",
        ),
        pytest.param(
            {"weekday": WeekDay.MONDAY},
            {"weekday": WeekDay.TUESDAY},
            {"weekday": {"old": "monday", "new": "tuesday"}},
            id="weekday",
        ),
        pytest.param(
            {"week": WEEK},
            {"week": WEEK_2},
            {"week": {"old": "2026-01-05", "new": "2026-01-12"}},
            id="week",
        ),
        pytest.param(
            {"type_": "T"},
            {"type_": "TP"},
            {"type": {"old": "T", "new": "TP"}},
            id="type",
        ),
        pytest.param(
            {"original_block_id": uid(500)},
            {"original_block_id": uid(501)},
            {"original_block_id": {"old": uid(500).hex, "new": uid(501).hex}},
            id="original_block_id",
        ),
    ],
)
def test_single_changed_column_is_reported_alone(
    dbs,
    initial: dict[str, Any],
    general: dict[str, Any],
    change: dict[str, Any],
) -> None:
    session_id = _seed_both(dbs, 100, initial, general)

    assert _changes(dbs) == {session_id: change}


def test_all_changed_columns_are_reported_together(dbs) -> None:
    session_id = _seed_both(
        dbs,
        100,
        {
            "start_time": 830,
            "duration": 2,
            "weekday": WeekDay.MONDAY,
            "week": WEEK,
            "type_": "T",
            "original_block_id": uid(500),
        },
        {
            "start_time": 1400,
            "duration": 4,
            "weekday": WeekDay.SATURDAY,
            "week": WEEK_3,
            "type_": "PL",
            "original_block_id": uid(501),
        },
    )

    assert _changes(dbs) == {
        session_id: {
            "start_time": {"old": 830, "new": 1400},
            "duration": {"old": 2, "new": 4},
            "weekday": {"old": "monday", "new": "saturday"},
            "week": {"old": "2026-01-05", "new": "2026-01-19"},
            "type": {"old": "T", "new": "PL"},
            "original_block_id": {"old": uid(500).hex, "new": uid(501).hex},
        },
    }


def test_changes_are_keyed_by_the_dashless_lowercase_session_id(dbs) -> None:
    session_id = UUID("0190A1B2-C3D4-7E5F-8A9B-0C1D2E3F4A5B")
    for db, start_time in ((dbs.initial, 830), (dbs.general, 1000)):
        seed_session(db, session_id=session_id, start_time=start_time, original_block_id=uid(500))

    assert _changes(dbs) == {
        "0190a1b2c3d47e5f8a9b0c1d2e3f4a5b": {"start_time": {"old": 830, "new": 1000}},
    }


def test_each_week_of_a_recurring_block_is_reported_under_its_own_session(dbs) -> None:
    for number, week in ((100, WEEK), (101, WEEK_2), (102, WEEK_3)):
        _seed_both(
            dbs,
            number,
            {"week": week, "original_block_id": uid(500)},
            {"week": week, "original_block_id": uid(500), "start_time": 1000},
        )

    moved = {"start_time": {"old": 830, "new": 1000}}
    assert _changes(dbs) == {uid(100).hex: moved, uid(101).hex: moved, uid(102).hex: moved}


def test_only_the_changed_sessions_among_many_are_reported(dbs) -> None:
    # Thirty sessions; the even-numbered half moves from 08:30 to 10:00.
    for number in range(100, 130):
        _seed(dbs.initial, number, commit=False)
        _seed(dbs.general, number, start_time=1000 if number % 2 == 0 else 830, commit=False)
    dbs.initial.commit()
    dbs.general.commit()

    assert _changes(dbs) == {
        uid(number).hex: {"start_time": {"old": 830, "new": 1000}} for number in range(100, 130, 2)
    }


# ---------------------------------------------------------------------------
# -- get_changes_only: rooms and teachers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after", "added", "removed"),
    [
        pytest.param((ROOM_A,), (ROOM_A, ROOM_B), [ROOM_B_ROW], [], id="one-more"),
        pytest.param((ROOM_A, ROOM_B), (ROOM_A,), [], [ROOM_B_ROW], id="one-less"),
        pytest.param((ROOM_A,), (ROOM_B,), [ROOM_B_ROW], [ROOM_A_ROW], id="swapped"),
        pytest.param((), (ROOM_A,), [ROOM_A_ROW], [], id="first"),
        pytest.param((ROOM_A,), (), [], [ROOM_A_ROW], id="last"),
    ],
)
def test_room_change_lists_the_rooms_added_and_removed(
    dbs,
    before: tuple[UUID, ...],
    after: tuple[UUID, ...],
    added: list[dict[str, Any]],
    removed: list[dict[str, Any]],
) -> None:
    session_id = _seed_both(dbs, 100, {"rooms": before}, {"rooms": after})

    assert _changes(dbs) == {session_id: {"rooms": {"added": added, "removed": removed}}}


@pytest.mark.parametrize(
    ("before", "after", "added", "removed"),
    [
        pytest.param((TEACHER_A,), (TEACHER_A, TEACHER_B), [TEACHER_B_ROW], [], id="one-more"),
        pytest.param((TEACHER_A, TEACHER_B), (TEACHER_A,), [], [TEACHER_B_ROW], id="one-less"),
        pytest.param((TEACHER_A,), (TEACHER_B,), [TEACHER_B_ROW], [TEACHER_A_ROW], id="swapped"),
        pytest.param((), (TEACHER_A,), [TEACHER_A_ROW], [], id="first"),
        pytest.param((TEACHER_A,), (), [], [TEACHER_A_ROW], id="last"),
    ],
)
def test_teacher_change_lists_the_teachers_added_and_removed(
    dbs,
    before: tuple[UUID, ...],
    after: tuple[UUID, ...],
    added: list[dict[str, Any]],
    removed: list[dict[str, Any]],
) -> None:
    session_id = _seed_both(dbs, 100, {"teachers": before}, {"teachers": after})

    assert _changes(dbs) == {session_id: {"teachers": {"added": added, "removed": removed}}}


def test_several_rooms_and_teachers_added_and_removed_in_one_session(dbs) -> None:
    for db in (dbs.initial, dbs.general):
        _seed_third_of_each(db)
        make_room(db, id=uid(33), name="B103")
        make_teacher(db, id=uid(43), number=4, acronym="DD", name="Duarte Delta")
    session_id = _seed_both(
        dbs,
        100,
        {"rooms": (ROOM_A, ROOM_B), "teachers": (TEACHER_A, TEACHER_B)},
        {"rooms": (ROOM_C, uid(33)), "teachers": (TEACHER_C, uid(43))},
    )

    changes = _changes(dbs)

    fourth_room = ROOM_A_ROW | {"room_id": uid(33).hex, "room_name": "B103"}
    fourth_teacher = {
        "teacher_id": uid(43).hex,
        "teacher_number": 4,
        "teacher_acronym": "DD",
        "teacher_name": "Duarte Delta",
    }
    assert changes.keys() == {session_id}
    assert changes[session_id].keys() == {"rooms", "teachers"}
    rooms, teachers = changes[session_id]["rooms"], changes[session_id]["teachers"]
    assert _by_id(rooms["added"]) == [ROOM_C_ROW, fourth_room]
    assert _by_id(rooms["removed"]) == [ROOM_A_ROW, ROOM_B_ROW]
    assert _by_id(teachers["added"]) == [TEACHER_C_ROW, fourth_teacher]
    assert _by_id(teachers["removed"]) == [TEACHER_A_ROW, TEACHER_B_ROW]


def test_two_sessions_exchanging_rooms_each_get_their_own_change(dbs) -> None:
    first = _seed_both(dbs, 100, {"rooms": (ROOM_A,)}, {"rooms": (ROOM_B,)})
    second = _seed_both(dbs, 101, {"rooms": (ROOM_B,)}, {"rooms": (ROOM_A,)})

    assert _changes(dbs) == {
        first: {"rooms": {"added": [ROOM_B_ROW], "removed": [ROOM_A_ROW]}},
        second: {"rooms": {"added": [ROOM_A_ROW], "removed": [ROOM_B_ROW]}},
    }


def test_room_without_type_size_or_seats_is_listed_with_nulls(dbs) -> None:
    for db in (dbs.initial, dbs.general):
        make_room(db, id=uid(33), name="B103", type=None, size=None, seats=None)
    session_id = _seed_both(dbs, 100, {"rooms": (ROOM_A,)}, {"rooms": (ROOM_A, uid(33))})

    bare_room = {
        "room_id": uid(33).hex,
        "room_name": "B103",
        "room_type": None,
        "room_size": None,
        "room_seats": None,
    }
    assert _changes(dbs) == {session_id: {"rooms": {"added": [bare_room], "removed": []}}}


# ---------------------------------------------------------------------------
# -- get_changes_only: class-subject pairs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after", "added", "removed"),
    [
        pytest.param(
            ((CLASS_A, SUBJECT_A),),
            ((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_A)),
            [CLASS_B_PART | SUBJECT_A_PART],
            [],
            id="class-joins",
        ),
        pytest.param(
            ((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_A)),
            ((CLASS_A, SUBJECT_A),),
            [],
            [CLASS_B_PART | SUBJECT_A_PART],
            id="class-leaves",
        ),
        pytest.param(
            ((CLASS_A, SUBJECT_A),),
            ((CLASS_A, SUBJECT_B),),
            [CLASS_A_PART | SUBJECT_B_PART],
            [CLASS_A_PART | SUBJECT_A_PART],
            id="same-class-other-subject",
        ),
        pytest.param(
            ((CLASS_A, SUBJECT_A),),
            ((CLASS_B, SUBJECT_A),),
            [CLASS_B_PART | SUBJECT_A_PART],
            [CLASS_A_PART | SUBJECT_A_PART],
            id="same-subject-other-class",
        ),
        pytest.param(
            ((CLASS_A, SUBJECT_A),),
            ((CLASS_B, SUBJECT_B),),
            [CLASS_B_PART | SUBJECT_B_PART],
            [CLASS_A_PART | SUBJECT_A_PART],
            id="other-class-and-subject",
        ),
        pytest.param((), ((CLASS_A, SUBJECT_A),), [CLASS_A_PART | SUBJECT_A_PART], [], id="first"),
        pytest.param(((CLASS_A, SUBJECT_A),), (), [], [CLASS_A_PART | SUBJECT_A_PART], id="last"),
    ],
)
def test_class_subject_change_lists_the_pairs_added_and_removed(
    dbs,
    before: tuple[tuple[UUID, UUID], ...],
    after: tuple[tuple[UUID, UUID], ...],
    added: list[dict[str, Any]],
    removed: list[dict[str, Any]],
) -> None:
    session_id = _seed_both(dbs, 100, {"class_subjects": before}, {"class_subjects": after})

    assert _changes(dbs) == {
        session_id: {"class_subjects": {"added": added, "removed": removed}},
    }


def test_subject_change_of_a_shared_session_lists_a_pair_per_class(dbs) -> None:
    session_id = _seed_both(
        dbs,
        100,
        {"class_subjects": ((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_A))},
        {"class_subjects": ((CLASS_A, SUBJECT_B), (CLASS_B, SUBJECT_B))},
    )

    changes = _changes(dbs)

    assert changes.keys() == {session_id}
    assert changes[session_id].keys() == {"class_subjects"}
    pairs = changes[session_id]["class_subjects"]
    assert _by_id(pairs["added"]) == [
        CLASS_A_PART | SUBJECT_B_PART,
        CLASS_B_PART | SUBJECT_B_PART,
    ]
    assert _by_id(pairs["removed"]) == [
        CLASS_A_PART | SUBJECT_A_PART,
        CLASS_B_PART | SUBJECT_A_PART,
    ]


# ---------------------------------------------------------------------------
# -- get_changes_only: across columns, relations and sessions
# ---------------------------------------------------------------------------


def test_column_and_relation_changes_of_one_session_are_merged(dbs) -> None:
    session_id = _seed_both(
        dbs,
        100,
        {
            "start_time": 830,
            "rooms": (ROOM_A,),
            "teachers": (TEACHER_A,),
            "class_subjects": ((CLASS_A, SUBJECT_A),),
        },
        {
            "start_time": 1000,
            "rooms": (ROOM_B,),
            "teachers": (TEACHER_B,),
            "class_subjects": ((CLASS_A, SUBJECT_B),),
        },
    )

    assert _changes(dbs) == {
        session_id: {
            "start_time": {"old": 830, "new": 1000},
            "rooms": {"added": [ROOM_B_ROW], "removed": [ROOM_A_ROW]},
            "teachers": {"added": [TEACHER_B_ROW], "removed": [TEACHER_A_ROW]},
            "class_subjects": {
                "added": [CLASS_A_PART | SUBJECT_B_PART],
                "removed": [CLASS_A_PART | SUBJECT_A_PART],
            },
        },
    }


def test_sessions_in_one_database_only_are_not_changes(dbs) -> None:
    _seed_both(dbs, 100)
    _seed(dbs.general, 50, start_time=1030)
    _seed(dbs.initial, 60, start_time=1230)

    assert _changes(dbs) == {}


def test_changed_session_is_reported_among_added_and_removed_ones(dbs) -> None:
    # Sessions with lower and higher ids than the changed one, on either side.
    for number in (50, 150):
        _seed(dbs.general, number, start_time=1030)
    for number in (60, 160):
        _seed(dbs.initial, number, start_time=1230)
    session_id = _seed_both(
        dbs,
        100,
        {
            "rooms": (ROOM_A,),
            "teachers": (TEACHER_A,),
            "class_subjects": ((CLASS_A, SUBJECT_A),),
        },
        {
            "rooms": (ROOM_B,),
            "teachers": (TEACHER_B,),
            "class_subjects": ((CLASS_B, SUBJECT_B),),
        },
    )

    assert _changes(dbs) == {
        session_id: {
            "rooms": {"added": [ROOM_B_ROW], "removed": [ROOM_A_ROW]},
            "teachers": {"added": [TEACHER_B_ROW], "removed": [TEACHER_A_ROW]},
            "class_subjects": {
                "added": [CLASS_B_PART | SUBJECT_B_PART],
                "removed": [CLASS_A_PART | SUBJECT_A_PART],
            },
        },
    }


def test_repeated_calls_return_the_same_result(dbs) -> None:
    session_id = _seed_both(dbs, 100, {"rooms": (ROOM_A,)}, {"rooms": (ROOM_B,), "duration": 3})
    _seed(dbs.general, 50)

    with get_session(general_db(dbs.project_id)) as session:
        dao = SessionDAO(session)
        with DatabaseDiffDAO(session).attached_db(initial_db(dbs.project_id)) as alias:
            results = [
                (dao.get_added_removed_records(alias), dao.get_changes_only(alias))
                for _ in range(2)
            ]

    expected = (
        {"added": [_record(50)], "removed": []},
        {
            session_id: {
                "duration": {"old": 2, "new": 3},
                "rooms": {"added": [ROOM_B_ROW], "removed": [ROOM_A_ROW]},
            },
        },
    )
    assert results == [expected, expected]


@pytest.mark.parametrize("method", ["get_changes_only", "get_added_removed_records"])
def test_alias_that_is_not_an_identifier_is_rejected(dbs, method: str) -> None:
    with (
        get_session(general_db(dbs.project_id)) as session,
        pytest.raises(ValueError, match="valid SQLite identifiers"),
    ):
        getattr(SessionDAO(session), method)("initial; DROP TABLE sessions")


# ---------------------------------------------------------------------------
# -- get_added_removed_records
# ---------------------------------------------------------------------------


def test_identical_databases_have_nothing_added_or_removed(dbs) -> None:
    _seed_both(dbs, 100)
    _seed_both(dbs, 101, {"start_time": 1030}, {"start_time": 1030})

    assert _added_removed(dbs) == NOTHING


def test_empty_databases_have_nothing_added_or_removed(export_dbs) -> None:
    assert _added_removed(export_dbs) == NOTHING


def test_session_modified_in_place_is_neither_added_nor_removed(dbs) -> None:
    _seed_both(
        dbs,
        100,
        {"rooms": (ROOM_A,), "teachers": (TEACHER_A,), "class_subjects": ((CLASS_A, SUBJECT_A),)},
        {
            "start_time": 1000,
            "duration": 3,
            "weekday": WeekDay.FRIDAY,
            "week": WEEK_2,
            "type_": "TP",
            "original_block_id": uid(500),
            "rooms": (ROOM_B,),
            "teachers": (TEACHER_B,),
            "class_subjects": ((CLASS_B, SUBJECT_B),),
        },
    )

    assert _added_removed(dbs) == NOTHING


def test_session_only_in_the_current_database_is_added_with_its_details(dbs) -> None:
    _seed_both(dbs, 100)
    _seed(
        dbs.general,
        50,
        week=WEEK_2,
        weekday=WeekDay.THURSDAY,
        start_time=1430,
        duration=3,
        type_="TP",
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_B),),
    )

    assert _added_removed(dbs) == {
        "added": [
            {
                "id": uid(50).hex,
                "original_block_id": uid(1050).hex,
                "week": "2026-01-12",
                "weekday": "thursday",
                "start_time": 1430,
                "duration": 3,
                "type": "TP",
                "room_ids": [ROOM_B.hex],
                "rooms": ["B102"],
                "room_details": [ROOM_B_ROW],
                "teacher_ids": [TEACHER_B.hex],
                "teachers": [{"number": 2, "acronym": "BB", "name": "Bruno Beta"}],
                "teacher_details": [TEACHER_B_ROW],
                "class_ids": [CLASS_B.hex],
                "classes": ["1LEIC02"],
                "subject_ids": [SUBJECT_B.hex],
                "subjects": [{"name": "Engenharia de Software", "acronym": "ES", "code": "ES001"}],
            },
        ],
        "removed": [],
    }


def test_session_only_in_the_baseline_database_is_removed_with_its_details(dbs) -> None:
    _seed_both(dbs, 100)
    _seed(
        dbs.initial,
        60,
        week=WEEK_3,
        weekday=WeekDay.SATURDAY,
        start_time=900,
        duration=4,
        type_="PL",
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_B),),
    )

    assert _added_removed(dbs) == {
        "added": [],
        "removed": [
            _record(
                60,
                week="2026-01-19",
                weekday="saturday",
                start_time=900,
                duration=4,
                type="PL",
                room_ids=[ROOM_B.hex],
                rooms=["B102"],
                room_details=[ROOM_B_ROW],
                teacher_ids=[TEACHER_B.hex],
                teachers=[{"number": 2, "acronym": "BB", "name": "Bruno Beta"}],
                teacher_details=[TEACHER_B_ROW],
                class_ids=[CLASS_B.hex],
                classes=["1LEIC02"],
                subject_ids=[SUBJECT_B.hex],
                subjects=[{"name": "Engenharia de Software", "acronym": "ES", "code": "ES001"}],
            ),
        ],
    }


def test_added_and_removed_details_are_read_from_their_own_database(export_dbs) -> None:
    def record(number: int, tag: str) -> dict[str, Any]:
        room = {
            "room_id": ROOM_A.hex,
            "room_name": f"{tag} room",
            "room_type": f"{tag} type",
            "room_size": f"{tag} size",
            "room_seats": f"{tag} seats",
        }
        teacher = {
            "teacher_id": TEACHER_A.hex,
            "teacher_number": 7,
            "teacher_acronym": tag,
            "teacher_name": f"{tag} teacher",
        }
        subject = {"name": f"{tag} subject", "acronym": tag, "code": f"{tag}001"}
        return _record(
            number,
            rooms=[f"{tag} room"],
            room_details=[room],
            teachers=[{"number": 7, "acronym": tag, "name": f"{tag} teacher"}],
            teacher_details=[teacher],
            classes=[f"{tag} class"],
            subjects=[subject],
        )

    # The same ids name differently labelled rows in each database.
    for db, tag in ((export_dbs.initial, "OLD"), (export_dbs.general, "NEW")):
        year = make_year(db, commit=False)
        make_room(
            db,
            id=ROOM_A,
            name=f"{tag} room",
            type=f"{tag} type",
            size=f"{tag} size",
            seats=f"{tag} seats",
            commit=False,
        )
        make_teacher(db, id=TEACHER_A, number=7, acronym=tag, name=f"{tag} teacher", commit=False)
        make_class(db, year=year, id=CLASS_A, code=f"{tag} class", commit=False)
        make_subject(
            db,
            year=year,
            id=SUBJECT_A,
            number=7,
            code=f"{tag}001",
            acronym=tag,
            name=f"{tag} subject",
            commit=False,
        )
        db.commit()
    _seed(export_dbs.initial, 60)
    _seed(export_dbs.general, 50)

    assert _added_removed(export_dbs) == {
        "added": [record(50, "NEW")],
        "removed": [record(60, "OLD")],
    }


def test_session_without_rooms_teachers_or_classes_has_empty_lists(dbs) -> None:
    _seed(dbs.general, 50, rooms=(), teachers=(), class_subjects=())

    assert _added_removed(dbs) == {
        "added": [
            {
                "id": uid(50).hex,
                "original_block_id": uid(1050).hex,
                "week": "2026-01-05",
                "weekday": "monday",
                "start_time": 830,
                "duration": 2,
                "type": "T",
                "room_ids": [],
                "rooms": [],
                "room_details": [],
                "teacher_ids": [],
                "teachers": [],
                "teacher_details": [],
                "class_ids": [],
                "classes": [],
                "subject_ids": [],
                "subjects": [],
            },
        ],
        "removed": [],
    }


@pytest.mark.parametrize(
    ("relations", "empty"),
    [
        pytest.param(
            {"teachers": (), "class_subjects": ()},
            TEACHER_LISTS + CLASS_LISTS,
            id="rooms-only",
        ),
        pytest.param(
            {"rooms": (), "class_subjects": ()},
            ROOM_LISTS + CLASS_LISTS,
            id="teachers-only",
        ),
        pytest.param(
            {"rooms": (), "teachers": ()},
            ROOM_LISTS + TEACHER_LISTS,
            id="classes-only",
        ),
    ],
)
def test_session_with_one_kind_of_resource_lists_only_that_kind(
    dbs,
    relations: dict[str, Any],
    empty: tuple[str, ...],
) -> None:
    _seed(dbs.initial, 60, **relations)

    assert _added_removed(dbs) == {
        "added": [],
        "removed": [_record(60, **{key: [] for key in empty})],
    }


def test_several_rooms_teachers_and_classes_are_listed_once_each_by_name(dbs) -> None:
    _seed_third_of_each(dbs.general)
    # 3 rooms x 3 teachers x 3 classes, each linked in an order that is not the name order.
    _seed(
        dbs.general,
        50,
        rooms=(ROOM_B, ROOM_C, ROOM_A),
        teachers=(TEACHER_B, TEACHER_C, TEACHER_A),
        class_subjects=((CLASS_B, SUBJECT_A), (CLASS_C, SUBJECT_C), (CLASS_A, SUBJECT_B)),
    )

    assert _added_removed(dbs) == {
        "added": [
            _record(
                50,
                room_ids=[ROOM_C.hex, ROOM_A.hex, ROOM_B.hex],
                rooms=["A001", "B101", "B102"],
                room_details=[ROOM_C_ROW, ROOM_A_ROW, ROOM_B_ROW],
                teacher_ids=[TEACHER_A.hex, TEACHER_C.hex, TEACHER_B.hex],
                teachers=[
                    {"number": 1, "acronym": "AA", "name": "Ada Alpha"},
                    {"number": 3, "acronym": "AB", "name": "Carla Gama"},
                    {"number": 2, "acronym": "BB", "name": "Bruno Beta"},
                ],
                teacher_details=[TEACHER_A_ROW, TEACHER_C_ROW, TEACHER_B_ROW],
                class_ids=[CLASS_C.hex, CLASS_A.hex, CLASS_B.hex],
                classes=["1LEIC00", "1LEIC01", "1LEIC02"],
                subject_ids=[SUBJECT_C.hex, SUBJECT_B.hex, SUBJECT_A.hex],
                subjects=[
                    {"name": "Bases de Dados", "acronym": "BD", "code": "BD001"},
                    {"name": "Engenharia de Software", "acronym": "ES", "code": "ES001"},
                    {"name": "Inteligencia Artificial", "acronym": "IA", "code": "IA001"},
                ],
            ),
        ],
        "removed": [],
    }


def test_subject_shared_by_several_classes_is_listed_once(dbs) -> None:
    _seed(dbs.initial, 60, class_subjects=((CLASS_B, SUBJECT_A), (CLASS_A, SUBJECT_A)))

    assert _added_removed(dbs) == {
        "added": [],
        "removed": [
            _record(60, class_ids=[CLASS_A.hex, CLASS_B.hex], classes=["1LEIC01", "1LEIC02"]),
        ],
    }


def test_room_without_type_size_or_seats_has_null_details(dbs) -> None:
    make_room(dbs.general, id=uid(33), name="B103", type=None, size=None, seats=None)
    _seed(dbs.general, 50, rooms=(uid(33),))

    bare_room = {
        "room_id": uid(33).hex,
        "room_name": "B103",
        "room_type": None,
        "room_size": None,
        "room_seats": None,
    }
    assert _added_removed(dbs) == {
        "added": [_record(50, room_ids=[uid(33).hex], rooms=["B103"], room_details=[bare_room])],
        "removed": [],
    }


def test_every_added_and_removed_session_is_listed(dbs) -> None:
    _seed_both(dbs, 100)
    _seed_both(dbs, 101, {"start_time": 1030}, {"start_time": 1100})
    for number, start_time in ((50, 1230), (150, 1430), (250, 1630)):
        _seed(dbs.general, number, start_time=start_time)
    for number, start_time in ((60, 1830), (160, 2030)):
        _seed(dbs.initial, number, start_time=start_time)

    records = _added_removed(dbs)

    assert _by_id(records["added"]) == [
        _record(50, start_time=1230),
        _record(150, start_time=1430),
        _record(250, start_time=1630),
    ]
    assert _by_id(records["removed"]) == [
        _record(60, start_time=1830),
        _record(160, start_time=2030),
    ]


def test_records_carry_dashless_lowercase_ids(dbs) -> None:
    session_id = UUID("0190A1B2-C3D4-7E5F-8A9B-0C1D2E3F4A5B")
    block_id = UUID("0190A1B2-C3D4-7E5F-8A9B-0C1D2E3F4AFF")
    room_id = UUID("0190A1B2-C3D4-7E5F-8A9B-0C1D2E3F4ABC")
    make_room(dbs.general, id=room_id, name="B103")
    seed_session(
        dbs.general,
        session_id=session_id,
        start_time=830,
        original_block_id=block_id,
        rooms=(room_id,),
    )

    room = ROOM_A_ROW | {"room_id": "0190a1b2c3d47e5f8a9b0c1d2e3f4abc", "room_name": "B103"}
    assert _added_removed(dbs) == {
        "added": [
            _record(
                0,
                id="0190a1b2c3d47e5f8a9b0c1d2e3f4a5b",
                original_block_id="0190a1b2c3d47e5f8a9b0c1d2e3f4aff",
                room_ids=["0190a1b2c3d47e5f8a9b0c1d2e3f4abc"],
                rooms=["B103"],
                room_details=[room],
            ),
        ],
        "removed": [],
    }
