"""Integration tests for conflict detection (``get_conflicting_slots``).

``RoomDAO``, ``TeacherDAO`` and ``ClassDAO`` share one implementation in
``ConflictResourceDAO``: SQLite finds the days on which a resource has
overlapping sessions, and only those days are loaded and merged into conflict
windows. A resource is in conflict when two of its sessions overlap on the same
week and weekday.
"""

import uuid

from sqlalchemy.orm import Session

from src.projects.projects_db.dao import ClassDAO, RoomDAO, TeacherDAO
from src.projects.projects_db.schemas.weekday import WeekDay
from tests.integration._export_seed import (
    CLASS_A,
    CLASS_B,
    ROOM_A,
    ROOM_B,
    SUBJECT_A,
    SUBJECT_B,
    TEACHER_A,
    TEACHER_B,
    WEEK,
    WEEK_2,
    seed_reference_data,
    seed_session,
    uid,
)


def _seed(db: Session, number: int, start_time: int, **overrides: object) -> uuid.UUID:
    """Seed session ``number``; by default in room A, with teacher A and class A."""
    session_id = uid(500 + number)
    seed_session(
        db,
        session_id=session_id,
        start_time=start_time,
        original_block_id=uid(600 + number),
        **overrides,
    )
    return session_id


# ---------------------------------------------------------------------------
# -- What counts as an overlap
# ---------------------------------------------------------------------------


def test_no_sessions_means_no_conflicts(project_db: Session) -> None:
    seed_reference_data(project_db)

    assert RoomDAO(project_db).get_conflicting_slots() == []
    assert TeacherDAO(project_db).get_conflicting_slots() == []
    assert ClassDAO(project_db).get_conflicting_slots() == []


def test_back_to_back_sessions_do_not_conflict(project_db: Session) -> None:
    seed_reference_data(project_db)
    _seed(project_db, 1, 830, duration=2)  # 08:30 - 09:30
    _seed(project_db, 2, 930, duration=2)  # 09:30 - 10:30

    assert RoomDAO(project_db).get_conflicting_slots() == []


def test_overlapping_sessions_form_one_conflict_window(project_db: Session) -> None:
    seed_reference_data(project_db)
    first = _seed(project_db, 1, 830, duration=2)  # 08:30 - 09:30
    second = _seed(project_db, 2, 900, duration=2)  # 09:00 - 10:00

    (conflict,) = RoomDAO(project_db).get_conflicting_slots()

    assert conflict.room_id == ROOM_A
    assert conflict.room_name == "B101"
    assert (conflict.week, conflict.weekday) == (WEEK, WeekDay.MONDAY)
    # The window spans both sessions: 08:30 to 10:00, three half-hour slots.
    assert (conflict.start_time, conflict.duration) == (830, 3)
    assert conflict.collisions == 2
    assert set(conflict.session_ids) == {first, second}
    assert conflict.weeks == [WEEK]


def test_long_session_overlapping_several_later_ones_is_one_conflict(project_db: Session) -> None:
    seed_reference_data(project_db)
    long_one = _seed(project_db, 1, 800, duration=8)  # 08:00 - 12:00
    inside = _seed(project_db, 2, 900, duration=2)  # 09:00 - 10:00
    # Starts after the previous session ended, but while the long one is still running.
    later = _seed(project_db, 3, 1100, duration=2)  # 11:00 - 12:00

    (conflict,) = RoomDAO(project_db).get_conflicting_slots()

    assert set(conflict.session_ids) == {long_one, inside, later}
    assert (conflict.start_time, conflict.duration) == (800, 8)
    assert conflict.collisions == 3


def test_two_separate_overlaps_on_the_same_day_are_two_conflicts(project_db: Session) -> None:
    seed_reference_data(project_db)
    morning = {_seed(project_db, 1, 830), _seed(project_db, 2, 900)}
    afternoon = {_seed(project_db, 3, 1400), _seed(project_db, 4, 1430)}

    conflicts = RoomDAO(project_db).get_conflicting_slots()

    assert [set(conflict.session_ids) for conflict in conflicts] == [morning, afternoon]


# ---------------------------------------------------------------------------
# -- What keeps sessions apart
# ---------------------------------------------------------------------------


def test_same_time_on_another_weekday_week_or_room_does_not_conflict(project_db: Session) -> None:
    seed_reference_data(project_db)
    _seed(project_db, 1, 830)
    _seed(project_db, 2, 830, weekday=WeekDay.TUESDAY)
    _seed(project_db, 3, 830, week=WEEK_2)
    _seed(project_db, 4, 830, rooms=(ROOM_B,))

    assert RoomDAO(project_db).get_conflicting_slots() == []


def test_only_the_resource_that_overlaps_is_reported(project_db: Session) -> None:
    seed_reference_data(project_db)
    # Same room and time, but different teachers and classes.
    _seed(project_db, 1, 830)
    _seed(
        project_db,
        2,
        830,
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_A),),
    )

    assert len(RoomDAO(project_db).get_conflicting_slots()) == 1
    assert TeacherDAO(project_db).get_conflicting_slots() == []
    assert ClassDAO(project_db).get_conflicting_slots() == []


def test_clean_days_of_a_conflicting_resource_are_left_out(project_db: Session) -> None:
    seed_reference_data(project_db)
    overlapping = {_seed(project_db, 1, 830), _seed(project_db, 2, 900)}
    # Room A again, on days without any overlap.
    _seed(project_db, 3, 830, weekday=WeekDay.TUESDAY)
    _seed(project_db, 4, 1400, weekday=WeekDay.WEDNESDAY)
    _seed(project_db, 5, 830, week=WEEK_2, weekday=WeekDay.THURSDAY)

    (conflict,) = RoomDAO(project_db).get_conflicting_slots()

    assert set(conflict.session_ids) == overlapping


# ---------------------------------------------------------------------------
# -- Recurring conflicts
# ---------------------------------------------------------------------------


def test_the_same_overlap_in_several_weeks_is_one_recurring_conflict(project_db: Session) -> None:
    seed_reference_data(project_db)
    sessions = {
        _seed(project_db, 1, 830),
        _seed(project_db, 2, 900),
        _seed(project_db, 3, 830, week=WEEK_2),
        _seed(project_db, 4, 900, week=WEEK_2),
    }

    (conflict,) = RoomDAO(project_db).get_conflicting_slots()

    assert conflict.week == WEEK
    assert conflict.weeks == [WEEK, WEEK_2]
    assert set(conflict.session_ids) == sessions
    # Two sessions collide each week; the weeks do not add up.
    assert conflict.collisions == 2


# ---------------------------------------------------------------------------
# -- Teachers and classes
# ---------------------------------------------------------------------------


def test_teacher_conflict_carries_the_teacher_identity(project_db: Session) -> None:
    seed_reference_data(project_db)
    # Same teacher in two rooms at once.
    first = _seed(project_db, 1, 830)
    second = _seed(project_db, 2, 900, rooms=(ROOM_B,), class_subjects=((CLASS_B, SUBJECT_A),))

    (conflict,) = TeacherDAO(project_db).get_conflicting_slots()

    assert conflict.teacher_id == TEACHER_A
    assert (conflict.teacher_number, conflict.teacher_acronym) == (1, "AA")
    assert conflict.teacher_name == "Ada Alpha"
    assert set(conflict.session_ids) == {first, second}
    assert RoomDAO(project_db).get_conflicting_slots() == []


def test_class_conflict_lists_only_that_class_subjects(project_db: Session) -> None:
    seed_reference_data(project_db)
    # Class A has two subjects at once; class B shares one of those sessions.
    _seed(project_db, 1, 830, class_subjects=((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_B)))
    _seed(
        project_db,
        2,
        900,
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_A, SUBJECT_B),),
    )

    (conflict,) = ClassDAO(project_db).get_conflicting_slots()

    assert conflict.class_id == CLASS_A
    assert conflict.class_code == "1LEIC01"
    assert conflict.subject_labels == ["ES (ES001)", "IA (IA001)"]
