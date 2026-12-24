"""Integration tests for ``ExportSnapshotDAO``.

The exporter describes each changed session with a snapshot: the session's own
columns plus its rooms, teachers, classes and subjects. The DAO reads whichever
project database its session is bound to, so the same code loads the baseline
and the current state. It also lists the weeks each recurring block runs in.
"""

import datetime
import uuid

import pytest
from sqlalchemy.orm import Session

from src.projects.projects_db.dao import ExportSnapshotDAO
from src.projects.projects_db.schemas.weekday import WeekDay
from tests.factories import make_class, make_room, make_subject, make_teacher, make_year
from tests.integration._export_seed import (
    CLASS_A,
    ROOM_A,
    ROOM_A_ROW,
    ROOM_B,
    ROOM_B_ROW,
    SUBJECT_A_SNAPSHOT,
    SUBJECT_B,
    SUBJECT_B_SNAPSHOT,
    TEACHER_A,
    TEACHER_A_SNAPSHOT,
    TEACHER_B,
    TEACHER_B_SNAPSHOT,
    WEEK,
    WEEK_2,
    WEEK_3,
    seed_reference_data,
    seed_session,
    uid,
)

# The fields each kind of resource fills, as they are for a session that has none.
NO_ROOMS = {"room_ids": (), "rooms": [], "room_details": ()}
NO_TEACHERS = {"teacher_ids": (), "teachers": ()}
NO_CLASSES = {"class_ids": (), "classes": [], "subjects": ()}


def _seed(db: Session, number: int, **overrides: object) -> uuid.UUID:
    """Seed session ``number``: Monday 08:30 of the first week, room A, teacher A, class A."""
    session_id = uid(100 + number)
    values = {"start_time": 830, "original_block_id": uid(200 + number), **overrides}
    seed_session(db, session_id=session_id, **values)
    return session_id


def _seed_bare(db: Session, number: int, **overrides: object) -> uuid.UUID:
    """Seed session ``number`` with no room, teacher or class unless given."""
    values = {"rooms": (), "teachers": (), "class_subjects": (), **overrides}
    return _seed(db, number, **values)


def _default_snapshot(number: int) -> dict:
    """The snapshot of session ``number`` when ``_seed`` was given no overrides."""
    return {
        "id": uid(100 + number),
        "start_time": 830,
        "duration": 2,
        "weekday": WeekDay.MONDAY,
        "week": WEEK,
        "original_block_id": uid(200 + number),
        "room_ids": (ROOM_A.hex,),
        "rooms": ["B101"],
        "room_details": (ROOM_A_ROW,),
        "teacher_ids": (TEACHER_A.hex,),
        "teachers": (TEACHER_A_SNAPSHOT,),
        "class_ids": (CLASS_A.hex,),
        "classes": ["1LEIC01"],
        "subjects": (SUBJECT_A_SNAPSHOT,),
    }


# ---------------------------------------------------------------------------
# -- Which sessions are returned
# ---------------------------------------------------------------------------


def test_no_ids_give_no_snapshots(project_db: Session) -> None:
    seed_reference_data(project_db)
    _seed(project_db, 1)

    assert ExportSnapshotDAO(project_db).get_session_snapshots([]) == {}


def test_unknown_ids_give_no_snapshots(project_db: Session) -> None:
    seed_reference_data(project_db)
    _seed(project_db, 1)

    assert ExportSnapshotDAO(project_db).get_session_snapshots([uid(999)]) == {}


def test_only_the_requested_sessions_that_exist_are_returned(project_db: Session) -> None:
    seed_reference_data(project_db)
    first = _seed(project_db, 1)
    _seed(project_db, 2, start_time=1000)

    snapshots = ExportSnapshotDAO(project_db).get_session_snapshots([first, uid(999)])

    assert snapshots == {first: _default_snapshot(1)}


def test_the_same_id_asked_twice_gives_one_snapshot(project_db: Session) -> None:
    seed_reference_data(project_db)
    session_id = _seed(project_db, 1)

    snapshots = ExportSnapshotDAO(project_db).get_session_snapshots([session_id, session_id])

    assert snapshots == {session_id: _default_snapshot(1)}


# ---------------------------------------------------------------------------
# -- What a snapshot holds
# ---------------------------------------------------------------------------


def test_snapshot_holds_the_session_columns_and_its_resources(project_db: Session) -> None:
    seed_reference_data(project_db)
    session_id = _seed(
        project_db,
        1,
        start_time=1430,
        duration=3,
        weekday=WeekDay.THURSDAY,
        week=WEEK_2,
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_A, SUBJECT_B),),
    )

    snapshots = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])

    assert snapshots == {
        session_id: {
            "id": session_id,
            "start_time": 1430,
            "duration": 3,
            "weekday": WeekDay.THURSDAY,
            "week": WEEK_2,
            "original_block_id": uid(201),
            "room_ids": (ROOM_B.hex,),
            "rooms": ["B102"],
            "room_details": (ROOM_B_ROW,),
            "teacher_ids": (TEACHER_B.hex,),
            "teachers": (TEACHER_B_SNAPSHOT,),
            "class_ids": (CLASS_A.hex,),
            "classes": ["1LEIC01"],
            "subjects": (SUBJECT_B_SNAPSHOT,),
        },
    }


@pytest.mark.parametrize(
    ("missing", "empty_fields"),
    [
        ({"rooms": ()}, NO_ROOMS),
        ({"teachers": ()}, NO_TEACHERS),
        ({"class_subjects": ()}, NO_CLASSES),
        (
            {"rooms": (), "teachers": (), "class_subjects": ()},
            {**NO_ROOMS, **NO_TEACHERS, **NO_CLASSES},
        ),
    ],
    ids=["no rooms", "no teachers", "no classes", "nothing"],
)
def test_resources_a_session_does_not_have_are_empty(
    project_db: Session,
    missing: dict,
    empty_fields: dict,
) -> None:
    seed_reference_data(project_db)
    session_id = _seed(project_db, 1, **missing)

    snapshots = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])

    assert snapshots == {session_id: {**_default_snapshot(1), **empty_fields}}


def test_room_without_type_size_or_seats_keeps_them_empty(project_db: Session) -> None:
    room = make_room(project_db, id=uid(30), name="Online", type=None, size=None, seats=None)
    session_id = _seed_bare(project_db, 1, rooms=(room.id,))

    snapshot = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])[session_id]

    assert snapshot["room_details"] == (
        {
            "room_id": uid(30).hex,
            "room_name": "Online",
            "room_type": None,
            "room_size": None,
            "room_seats": None,
        },
    )


def test_each_session_gets_only_its_own_resources(project_db: Session) -> None:
    seed_reference_data(project_db)
    first = _seed(project_db, 1)
    # The same class as the first session, but with another subject.
    second = _seed(
        project_db,
        2,
        start_time=1000,
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_A, SUBJECT_B),),
    )

    snapshots = ExportSnapshotDAO(project_db).get_session_snapshots([first, second])

    assert snapshots == {
        first: _default_snapshot(1),
        second: {
            **_default_snapshot(2),
            "start_time": 1000,
            "room_ids": (ROOM_B.hex,),
            "rooms": ["B102"],
            "room_details": (ROOM_B_ROW,),
            "teacher_ids": (TEACHER_B.hex,),
            "teachers": (TEACHER_B_SNAPSHOT,),
            "subjects": (SUBJECT_B_SNAPSHOT,),
        },
    }


# ---------------------------------------------------------------------------
# -- Several resources on one session
# ---------------------------------------------------------------------------

# In the tests below the ids, the order the rows are inserted in and the order
# they are linked to the session all differ from the order expected back.


def test_rooms_are_ordered_by_name(project_db: Session) -> None:
    make_room(project_db, id=uid(32), name="C3")
    make_room(project_db, id=uid(33), name="A1")
    make_room(project_db, id=uid(31), name="B2")
    session_id = _seed_bare(project_db, 1, rooms=(uid(31), uid(33), uid(32)))

    snapshot = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])[session_id]

    assert snapshot["rooms"] == ["A1", "B2", "C3"]
    assert snapshot["room_ids"] == (uid(33).hex, uid(31).hex, uid(32).hex)
    assert [(room["room_id"], room["room_name"]) for room in snapshot["room_details"]] == [
        (uid(33).hex, "A1"),
        (uid(31).hex, "B2"),
        (uid(32).hex, "C3"),
    ]


def test_teachers_are_ordered_by_number(project_db: Session) -> None:
    make_teacher(project_db, id=uid(42), number=30, acronym="MM", name="Marta Melo")
    make_teacher(project_db, id=uid(43), number=10, acronym="ZZ", name="Zita Zarco")
    make_teacher(project_db, id=uid(41), number=20, acronym="AA", name="Abel Antunes")
    session_id = _seed_bare(project_db, 1, teachers=(uid(41), uid(43), uid(42)))

    snapshot = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])[session_id]

    assert snapshot["teachers"] == (
        {"number": 10, "name": "Zita Zarco", "acronym": "ZZ"},
        {"number": 20, "name": "Abel Antunes", "acronym": "AA"},
        {"number": 30, "name": "Marta Melo", "acronym": "MM"},
    )
    assert snapshot["teacher_ids"] == (uid(43).hex, uid(41).hex, uid(42).hex)


def test_classes_are_ordered_by_code_and_class_ids_by_id(project_db: Session) -> None:
    year = make_year(project_db)
    subject = make_subject(project_db, year=year, id=uid(10), code="S1", acronym="S", name="Só")
    make_class(project_db, year=year, id=uid(22), code="1C")
    make_class(project_db, year=year, id=uid(23), code="1A")
    make_class(project_db, year=year, id=uid(21), code="1B")
    session_id = _seed_bare(
        project_db,
        1,
        class_subjects=((uid(21), subject.id), (uid(23), subject.id), (uid(22), subject.id)),
    )

    snapshot = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])[session_id]

    assert snapshot["classes"] == ["1A", "1B", "1C"]
    assert snapshot["class_ids"] == (uid(21).hex, uid(22).hex, uid(23).hex)


def test_subject_shared_by_several_classes_is_listed_once(project_db: Session) -> None:
    year = make_year(project_db)
    shared = make_subject(project_db, year=year, id=uid(11), code="AL1", acronym="AL", name="Alga")
    other = make_subject(project_db, year=year, id=uid(12), code="FI1", acronym="FI", name="Fis")
    make_class(project_db, year=year, id=uid(21), code="1A")
    make_class(project_db, year=year, id=uid(22), code="1B")
    make_class(project_db, year=year, id=uid(23), code="1C")
    session_id = _seed_bare(
        project_db,
        1,
        class_subjects=((uid(23), shared.id), (uid(22), other.id), (uid(21), shared.id)),
    )

    snapshot = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])[session_id]

    assert snapshot["classes"] == ["1A", "1B", "1C"]
    assert snapshot["subjects"] == (
        {"name": "Alga", "acronym": "AL", "code": "AL1"},
        {"name": "Fis", "acronym": "FI", "code": "FI1"},
    )


def test_subjects_follow_the_order_of_their_classes(project_db: Session) -> None:
    year = make_year(project_db)
    # The subject of the first class sorts after the subject of the second one.
    late = make_subject(project_db, year=year, id=uid(11), code="Z1", acronym="ZZ", name="Zoo")
    early = make_subject(project_db, year=year, id=uid(12), code="A1", acronym="AA", name="Arte")
    make_class(project_db, year=year, id=uid(22), code="1A")
    make_class(project_db, year=year, id=uid(21), code="1B")
    session_id = _seed_bare(
        project_db,
        1,
        class_subjects=((uid(21), early.id), (uid(22), late.id)),
    )

    snapshot = ExportSnapshotDAO(project_db).get_session_snapshots([session_id])[session_id]

    assert snapshot["classes"] == ["1A", "1B"]
    assert snapshot["subjects"] == (
        {"name": "Zoo", "acronym": "ZZ", "code": "Z1"},
        {"name": "Arte", "acronym": "AA", "code": "A1"},
    )


# ---------------------------------------------------------------------------
# -- Baseline and current databases
# ---------------------------------------------------------------------------


def test_snapshot_is_read_from_the_database_of_the_dao(export_dbs) -> None:
    session_id = uid(101)
    for db, start_time, room in (
        (export_dbs.initial, 830, ROOM_A),
        (export_dbs.general, 1000, ROOM_B),
    ):
        seed_reference_data(db)
        seed_session(
            db,
            session_id=session_id,
            start_time=start_time,
            original_block_id=uid(201),
            rooms=(room,),
        )

    baseline = ExportSnapshotDAO(export_dbs.initial).get_session_snapshots([session_id])
    current = ExportSnapshotDAO(export_dbs.general).get_session_snapshots([session_id])

    assert baseline == {session_id: _default_snapshot(1)}
    assert current == {
        session_id: {
            **_default_snapshot(1),
            "start_time": 1000,
            "room_ids": (ROOM_B.hex,),
            "rooms": ["B102"],
            "room_details": (ROOM_B_ROW,),
        },
    }


def test_session_that_exists_only_in_the_other_database_has_no_snapshot(export_dbs) -> None:
    seed_reference_data(export_dbs.general)
    session_id = _seed(export_dbs.general, 1)

    assert ExportSnapshotDAO(export_dbs.initial).get_session_snapshots([session_id]) == {}


# ---------------------------------------------------------------------------
# -- Weeks of a recurring block
# ---------------------------------------------------------------------------


def _seed_block(db: Session, block: uuid.UUID, weeks: dict[int, datetime.date]) -> None:
    """Seed one session of ``block`` per entry, keyed by session number."""
    for number, week in weeks.items():
        _seed_bare(db, number, original_block_id=block, week=week)


def test_no_block_ids_give_no_weeks(project_db: Session) -> None:
    _seed_block(project_db, uid(300), {1: WEEK})

    assert ExportSnapshotDAO(project_db).get_original_block_weeks([]) == {}


def test_unknown_blocks_are_left_out(project_db: Session) -> None:
    _seed_block(project_db, uid(300), {1: WEEK})
    dao = ExportSnapshotDAO(project_db)

    assert dao.get_original_block_weeks([uid(999)]) == {}
    assert dao.get_original_block_weeks([uid(300), uid(999)]) == {uid(300): [WEEK]}


def test_weeks_of_a_block_are_listed_in_order(project_db: Session) -> None:
    # Neither the session ids nor the insertion order follow the weeks.
    _seed_block(project_db, uid(300), {2: WEEK_3, 3: WEEK, 1: WEEK_2})

    weeks = ExportSnapshotDAO(project_db).get_original_block_weeks({uid(300)})

    assert weeks == {uid(300): [WEEK, WEEK_2, WEEK_3]}


def test_only_the_requested_blocks_are_returned(project_db: Session) -> None:
    # Both blocks run in the second week.
    _seed_block(project_db, uid(300), {1: WEEK, 2: WEEK_2})
    _seed_block(project_db, uid(301), {3: WEEK_2, 4: WEEK_3})
    dao = ExportSnapshotDAO(project_db)

    assert dao.get_original_block_weeks([uid(301)]) == {uid(301): [WEEK_2, WEEK_3]}
    assert dao.get_original_block_weeks([uid(300), uid(301)]) == {
        uid(300): [WEEK, WEEK_2],
        uid(301): [WEEK_2, WEEK_3],
    }


def test_the_same_block_asked_twice_lists_each_week_once(project_db: Session) -> None:
    _seed_block(project_db, uid(300), {1: WEEK, 2: WEEK_2})

    weeks = ExportSnapshotDAO(project_db).get_original_block_weeks([uid(300), uid(300)])

    assert weeks == {uid(300): [WEEK, WEEK_2]}


def test_block_weeks_are_read_from_the_database_of_the_dao(export_dbs) -> None:
    _seed_block(export_dbs.initial, uid(300), {1: WEEK, 2: WEEK_2})
    _seed_block(export_dbs.general, uid(300), {1: WEEK})

    baseline = ExportSnapshotDAO(export_dbs.initial).get_original_block_weeks([uid(300)])
    current = ExportSnapshotDAO(export_dbs.general).get_original_block_weeks([uid(300)])

    assert baseline == {uid(300): [WEEK, WEEK_2]}
    assert current == {uid(300): [WEEK]}
