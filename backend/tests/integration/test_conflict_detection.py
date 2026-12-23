"""Integration tests for conflict detection (``get_conflicting_slots``).

``RoomDAO``, ``TeacherDAO`` and ``ClassDAO`` share one implementation in
``ConflictResourceDAO``. A resource is in conflict when two of its sessions
overlap in time on the same week and weekday. Overlapping sessions are merged
into one window, and a window that repeats in several weeks is reported once.

``start_time`` is an ``HHMM`` integer (``830`` is 08:30) and ``duration`` counts
half-hour slots. Unless a test says otherwise, a session is seeded on Monday of
``WEEK`` for two slots, in room A, with teacher A, for class A studying subject A.
"""

import uuid
from collections.abc import Sequence

import pytest
from sqlalchemy.orm import Session

from src.projects.projects_db.dao import ClassDAO, RoomDAO, TeacherDAO
from src.projects.projects_db.schemas.class_ import ClassConflict
from src.projects.projects_db.schemas.conflict import ResourceConflict
from src.projects.projects_db.schemas.room import RoomConflict
from src.projects.projects_db.schemas.teacher import TeacherConflict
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
    WEEK_3,
    seed_reference_data,
    seed_session,
    uid,
)

type ConflictDAO = type[RoomDAO] | type[TeacherDAO] | type[ClassDAO]

ALL_DAOS = (RoomDAO, TeacherDAO, ClassDAO)

# The labels of subjects A and B: "<acronym> (<code>)".
IA = "IA (IA001)"
ES = "ES (ES001)"


@pytest.fixture
def seeded_db(project_db: Session) -> Session:
    """The project database holding the reference rooms, teachers, classes and subjects."""
    seed_reference_data(project_db)
    return project_db


def _seed(db: Session, number: int, start_time: int, **overrides: object) -> uuid.UUID:
    """Seed session ``number`` and return its id; ids sort in ``number`` order."""
    session_id = uid(500 + number)
    seed_session(
        db,
        session_id=session_id,
        start_time=start_time,
        original_block_id=uid(600 + number),
        **overrides,
    )
    return session_id


def _windows(conflicts: Sequence[ResourceConflict]) -> list[tuple[int, int, list[uuid.UUID]]]:
    """Reduce each conflict to its ``(start_time, duration, session_ids)``."""
    return [
        (conflict.start_time, conflict.duration, conflict.session_ids) for conflict in conflicts
    ]


# ---------------------------------------------------------------------------
# -- Nothing to report
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("dao", ALL_DAOS)
def test_no_sessions_means_no_conflicts(seeded_db: Session, dao: ConflictDAO) -> None:
    assert dao(seeded_db).get_conflicting_slots() == []


@pytest.mark.parametrize("dao", ALL_DAOS)
def test_single_session_is_not_a_conflict(seeded_db: Session, dao: ConflictDAO) -> None:
    _seed(seeded_db, 1, 830)

    assert dao(seeded_db).get_conflicting_slots() == []


@pytest.mark.parametrize(
    ("dao", "without"),
    [
        pytest.param(RoomDAO, {"rooms": ()}, id="no room"),
        pytest.param(TeacherDAO, {"teachers": ()}, id="no teacher"),
        pytest.param(ClassDAO, {"class_subjects": ()}, id="no class"),
    ],
)
def test_overlapping_session_without_the_resource_is_not_a_conflict(
    seeded_db: Session,
    dao: ConflictDAO,
    without: dict[str, object],
) -> None:
    _seed(seeded_db, 1, 830)
    _seed(seeded_db, 2, 900, **without)

    assert dao(seeded_db).get_conflicting_slots() == []


# ---------------------------------------------------------------------------
# -- What counts as an overlap
# ---------------------------------------------------------------------------


def test_back_to_back_sessions_do_not_conflict(seeded_db: Session) -> None:
    _seed(seeded_db, 1, 830)  # 08:30 - 09:30
    _seed(seeded_db, 2, 930)  # 09:30 - 10:30

    assert RoomDAO(seeded_db).get_conflicting_slots() == []


def test_sessions_overlapping_by_one_slot_form_one_window(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 830)  # 08:30 - 09:30
    second = _seed(seeded_db, 2, 900)  # 09:00 - 10:00

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    # The window spans both sessions: 08:30 to 10:00, three half-hour slots.
    assert _windows(conflicts) == [(830, 3, [first, second])]


def test_window_starts_at_the_earliest_session_whatever_the_seeding_order(
    seeded_db: Session,
) -> None:
    _seed(seeded_db, 1, 900)  # 09:00 - 10:00
    _seed(seeded_db, 2, 830)  # 08:30 - 09:30

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert (conflict.start_time, conflict.duration) == (830, 3)


def test_identical_sessions_conflict_over_their_own_slot(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 830)
    second = _seed(seeded_db, 2, 830)

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(830, 2, [first, second])]


def test_sessions_starting_together_span_the_longer_one(seeded_db: Session) -> None:
    short = _seed(seeded_db, 1, 830, duration=1)  # 08:30 - 09:00
    long_one = _seed(seeded_db, 2, 830, duration=4)  # 08:30 - 10:30

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(830, 4, [short, long_one])]


def test_session_inside_a_longer_one_keeps_the_longer_window(seeded_db: Session) -> None:
    outer = _seed(seeded_db, 1, 800, duration=6)  # 08:00 - 11:00
    inner = _seed(seeded_db, 2, 900)  # 09:00 - 10:00

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(800, 6, [outer, inner])]


def test_three_sessions_at_once_form_one_window(seeded_db: Session) -> None:
    sessions = [_seed(seeded_db, number, 830) for number in (1, 2, 3)]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(830, 2, sessions)]


def test_chain_of_overlaps_is_one_window(seeded_db: Session) -> None:
    # The first and the last only touch each other, but both overlap the middle one.
    first = _seed(seeded_db, 1, 800)  # 08:00 - 09:00
    middle = _seed(seeded_db, 2, 830)  # 08:30 - 09:30
    last = _seed(seeded_db, 3, 900)  # 09:00 - 10:00

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(800, 4, [first, middle, last])]


def test_long_session_overlapping_several_later_ones_is_one_window(seeded_db: Session) -> None:
    long_one = _seed(seeded_db, 1, 800, duration=8)  # 08:00 - 12:00
    inside = _seed(seeded_db, 2, 900)  # 09:00 - 10:00
    # Starts after the previous session ended, but while the long one is still running.
    later = _seed(seeded_db, 3, 1100)  # 11:00 - 12:00

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(800, 8, [long_one, inside, later])]


def test_session_starting_as_the_window_ends_is_left_out(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 800)  # 08:00 - 09:00
    second = _seed(seeded_db, 2, 830)  # 08:30 - 09:30
    _seed(seeded_db, 3, 930)  # 09:30 - 10:30

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(800, 3, [first, second])]


def test_two_separate_overlaps_on_the_same_day_are_two_conflicts(seeded_db: Session) -> None:
    morning = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]  # 08:30 - 10:00
    afternoon = [_seed(seeded_db, 3, 1400), _seed(seeded_db, 4, 1430)]  # 14:00 - 15:30

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(830, 3, morning), (1400, 3, afternoon)]


def test_sessions_alone_on_a_conflicting_day_are_left_out(seeded_db: Session) -> None:
    _seed(seeded_db, 1, 800)  # 08:00 - 09:00
    overlapping = [_seed(seeded_db, 2, 1000), _seed(seeded_db, 3, 1030)]  # 10:00 - 11:30
    _seed(seeded_db, 4, 1400)  # 14:00 - 15:00

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(1000, 3, overlapping)]


def test_sessions_overlapping_by_one_minute_conflict(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 830)  # 08:30 - 09:30
    second = _seed(seeded_db, 2, 929)  # 09:29 - 10:29

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert (conflict.start_time, conflict.session_ids) == (830, [first, second])


def test_sessions_right_after_midnight_conflict(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 0)  # 00:00 - 01:00
    second = _seed(seeded_db, 2, 30)  # 00:30 - 01:30

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert _windows(conflicts) == [(0, 3, [first, second])]


@pytest.mark.parametrize(
    ("start_times", "collisions"),
    [
        pytest.param((830, 900), 2, id="pair"),
        pytest.param((830, 830, 830), 3, id="three at once"),
        pytest.param((800, 830, 900), 3, id="chain"),
    ],
)
def test_collisions_counts_the_sessions_in_the_window(
    seeded_db: Session,
    start_times: tuple[int, ...],
    collisions: int,
) -> None:
    for number, start_time in enumerate(start_times, start=1):
        _seed(seeded_db, number, start_time)

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert conflict.collisions == collisions


# ---------------------------------------------------------------------------
# -- What keeps sessions apart
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dao", "elsewhere"),
    [
        pytest.param(RoomDAO, {"weekday": WeekDay.TUESDAY}, id="another weekday"),
        pytest.param(RoomDAO, {"week": WEEK_2}, id="another week"),
        pytest.param(RoomDAO, {"rooms": (ROOM_B,)}, id="another room"),
        pytest.param(TeacherDAO, {"teachers": (TEACHER_B,)}, id="another teacher"),
        pytest.param(ClassDAO, {"class_subjects": ((CLASS_B, SUBJECT_A),)}, id="another class"),
    ],
)
def test_same_time_elsewhere_does_not_conflict(
    seeded_db: Session,
    dao: ConflictDAO,
    elsewhere: dict[str, object],
) -> None:
    _seed(seeded_db, 1, 830)
    _seed(seeded_db, 2, 830, **elsewhere)

    assert dao(seeded_db).get_conflicting_slots() == []


def test_clean_days_of_a_conflicting_resource_are_left_out(seeded_db: Session) -> None:
    overlapping = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    # Room A again, on days without any overlap.
    _seed(seeded_db, 3, 830, weekday=WeekDay.TUESDAY)
    _seed(seeded_db, 4, 1400, weekday=WeekDay.WEDNESDAY)
    _seed(seeded_db, 5, 830, week=WEEK_2, weekday=WeekDay.THURSDAY)

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.weeks, conflict.weekday, conflict.session_ids) for conflict in conflicts] == [
        ([WEEK], WeekDay.MONDAY, overlapping),
    ]


def test_overlap_repeated_on_another_weekday_is_a_separate_conflict(seeded_db: Session) -> None:
    monday = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    tuesday = [
        _seed(seeded_db, 3, 830, weekday=WeekDay.TUESDAY),
        _seed(seeded_db, 4, 900, weekday=WeekDay.TUESDAY),
    ]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.weeks, conflict.weekday, conflict.session_ids) for conflict in conflicts] == [
        ([WEEK], WeekDay.MONDAY, monday),
        ([WEEK], WeekDay.TUESDAY, tuesday),
    ]


# ---------------------------------------------------------------------------
# -- Recurring conflicts
# ---------------------------------------------------------------------------


def test_the_same_overlap_in_several_weeks_is_one_recurring_conflict(seeded_db: Session) -> None:
    week_1 = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    week_2 = [_seed(seeded_db, 3, 830, week=WEEK_2), _seed(seeded_db, 4, 900, week=WEEK_2)]

    assert RoomDAO(seeded_db).get_conflicting_slots() == [
        RoomConflict(
            room_id=ROOM_A,
            room_name="B101",
            week=WEEK,
            weeks=[WEEK, WEEK_2],
            weekday=WeekDay.MONDAY,
            start_time=830,
            duration=3,
            # Two sessions collide each week; the weeks do not add up.
            collisions=2,
            session_ids=[*week_1, *week_2],
            subject_labels=[IA],
        ),
    ]


def test_weeks_are_listed_in_date_order_whatever_the_seeding_order(seeded_db: Session) -> None:
    for number, week in enumerate((WEEK_3, WEEK, WEEK_2)):
        _seed(seeded_db, 2 * number + 1, 830, week=week)
        _seed(seeded_db, 2 * number + 2, 900, week=week)

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert (conflict.week, conflict.weeks) == (WEEK, [WEEK, WEEK_2, WEEK_3])


def test_recurring_conflict_lists_only_the_weeks_it_happens_in(seeded_db: Session) -> None:
    for number, week in enumerate((WEEK, WEEK_3)):
        _seed(seeded_db, 2 * number + 1, 830, week=week)
        _seed(seeded_db, 2 * number + 2, 900, week=week)
    # The same room is used in the week in between, without any overlap.
    _seed(seeded_db, 5, 830, week=WEEK_2)

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert (conflict.week, conflict.weeks) == (WEEK, [WEEK, WEEK_3])


def test_different_window_in_another_week_is_a_separate_conflict(seeded_db: Session) -> None:
    week_1 = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]  # 08:30 - 10:00
    week_2 = [
        _seed(seeded_db, 3, 830, week=WEEK_2),
        _seed(seeded_db, 4, 900, week=WEEK_2, duration=3),  # 09:00 - 10:30
    ]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [
        (conflict.weeks, conflict.duration, conflict.session_ids) for conflict in conflicts
    ] == [
        ([WEEK], 3, week_1),
        ([WEEK_2], 4, week_2),
    ]


@pytest.mark.parametrize(
    ("in_week_1", "in_week_2"),
    [
        pytest.param(3, 2, id="first week busier"),
        pytest.param(2, 3, id="second week busier"),
    ],
)
def test_recurring_conflict_reports_the_most_sessions_colliding_in_one_week(
    seeded_db: Session,
    in_week_1: int,
    in_week_2: int,
) -> None:
    # Both weeks fill the same window, 08:30 - 10:00, with two or three sessions.
    session_ids: list[uuid.UUID] = []
    for week, count in ((WEEK, in_week_1), (WEEK_2, in_week_2)):
        for start_time in (830, 900, 900)[:count]:
            session_ids.append(_seed(seeded_db, len(session_ids) + 1, start_time, week=week))

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert conflict.weeks == [WEEK, WEEK_2]
    assert conflict.session_ids == session_ids
    assert conflict.collisions == 3


def test_one_off_overlap_is_reported_next_to_a_recurring_one(seeded_db: Session) -> None:
    recurring = [
        _seed(seeded_db, 1, 830),
        _seed(seeded_db, 2, 900),
        _seed(seeded_db, 3, 830, week=WEEK_2),
        _seed(seeded_db, 4, 900, week=WEEK_2),
    ]
    one_off = [_seed(seeded_db, 5, 1400, week=WEEK_2), _seed(seeded_db, 6, 1430, week=WEEK_2)]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [
        (conflict.weeks, conflict.start_time, conflict.session_ids) for conflict in conflicts
    ] == [
        ([WEEK, WEEK_2], 830, recurring),
        ([WEEK_2], 1400, one_off),
    ]


def test_same_time_on_another_weekday_of_another_week_is_not_a_recurrence(
    seeded_db: Session,
) -> None:
    monday = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    tuesday = [
        _seed(seeded_db, 3, 830, week=WEEK_2, weekday=WeekDay.TUESDAY),
        _seed(seeded_db, 4, 900, week=WEEK_2, weekday=WeekDay.TUESDAY),
    ]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.weeks, conflict.weekday, conflict.session_ids) for conflict in conflicts] == [
        ([WEEK], WeekDay.MONDAY, monday),
        ([WEEK_2], WeekDay.TUESDAY, tuesday),
    ]


def test_same_window_in_another_room_and_week_is_not_a_recurrence(seeded_db: Session) -> None:
    in_a = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    in_b = [
        _seed(seeded_db, 3, 830, week=WEEK_2, rooms=(ROOM_B,)),
        _seed(seeded_db, 4, 900, week=WEEK_2, rooms=(ROOM_B,)),
    ]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.room_id, conflict.weeks, conflict.session_ids) for conflict in conflicts] == [
        (ROOM_A, [WEEK], in_a),
        (ROOM_B, [WEEK_2], in_b),
    ]


# ---------------------------------------------------------------------------
# -- Order of the results
# ---------------------------------------------------------------------------


def test_conflicts_are_grouped_by_resource_before_time(seeded_db: Session) -> None:
    _seed(seeded_db, 1, 800, rooms=(ROOM_B,))
    _seed(seeded_db, 2, 830, rooms=(ROOM_B,))
    _seed(seeded_db, 3, 1400, week=WEEK_2)
    _seed(seeded_db, 4, 1430, week=WEEK_2)

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.room_name, conflict.week, conflict.start_time) for conflict in conflicts] == [
        ("B101", WEEK_2, 1400),
        ("B102", WEEK, 800),
    ]


def test_conflicts_of_a_resource_are_ordered_by_week_weekday_and_start_time(
    seeded_db: Session,
) -> None:
    slots = [
        (WEEK_2, WeekDay.MONDAY, 800),
        (WEEK, WeekDay.TUESDAY, 800),
        (WEEK, WeekDay.MONDAY, 1400),
        (WEEK, WeekDay.MONDAY, 900),
    ]
    for number, (week, weekday, start_time) in enumerate(slots):
        _seed(seeded_db, 2 * number + 1, start_time, week=week, weekday=weekday)
        _seed(seeded_db, 2 * number + 2, start_time + 30, week=week, weekday=weekday)

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.week, conflict.weekday, conflict.start_time) for conflict in conflicts] == [
        (WEEK, WeekDay.MONDAY, 900),
        (WEEK, WeekDay.MONDAY, 1400),
        (WEEK, WeekDay.TUESDAY, 800),
        (WEEK_2, WeekDay.MONDAY, 800),
    ]


@pytest.mark.xfail(
    strict=True,
    reason="conflicts are sorted by weekday name, so Friday is listed before Monday",
)
def test_conflicts_of_a_week_run_from_monday_to_saturday(seeded_db: Session) -> None:
    for number, weekday in enumerate(reversed(WeekDay)):
        _seed(seeded_db, 2 * number + 1, 830, weekday=weekday)
        _seed(seeded_db, 2 * number + 2, 900, weekday=weekday)

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [conflict.weekday for conflict in conflicts] == [
        WeekDay.MONDAY,
        WeekDay.TUESDAY,
        WeekDay.WEDNESDAY,
        WeekDay.THURSDAY,
        WeekDay.FRIDAY,
        WeekDay.SATURDAY,
    ]


def test_conflicts_of_a_day_are_ordered_by_start_time_even_when_one_recurs(
    seeded_db: Session,
) -> None:
    # The afternoon overlap also happens the week after, and that week is seeded first.
    _seed(seeded_db, 1, 1400, week=WEEK_2)
    _seed(seeded_db, 2, 1430, week=WEEK_2)
    _seed(seeded_db, 3, 1400)
    _seed(seeded_db, 4, 1430)
    _seed(seeded_db, 5, 900)
    _seed(seeded_db, 6, 930)

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.start_time, conflict.weeks) for conflict in conflicts] == [
        (900, [WEEK]),
        (1400, [WEEK, WEEK_2]),
    ]


def test_recurring_conflict_is_placed_by_its_first_week(seeded_db: Session) -> None:
    for number, week in enumerate((WEEK_3, WEEK)):
        _seed(seeded_db, 2 * number + 1, 1400, week=week)
        _seed(seeded_db, 2 * number + 2, 1430, week=week)
    _seed(seeded_db, 5, 800, week=WEEK_2)
    _seed(seeded_db, 6, 830, week=WEEK_2)

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.weeks, conflict.start_time) for conflict in conflicts] == [
        ([WEEK, WEEK_3], 1400),
        ([WEEK_2], 800),
    ]


def test_session_ids_are_sorted_by_id_not_by_start_time(seeded_db: Session) -> None:
    later = _seed(seeded_db, 1, 900)
    earlier = _seed(seeded_db, 2, 830)

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert conflict.session_ids == [later, earlier]


# ---------------------------------------------------------------------------
# -- Rooms
# ---------------------------------------------------------------------------


def test_room_used_twice_at_once_is_a_room_conflict_only(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 830)
    second = _seed(
        seeded_db,
        2,
        900,
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_B),),
    )

    assert RoomDAO(seeded_db).get_conflicting_slots() == [
        RoomConflict(
            room_id=ROOM_A,
            room_name="B101",
            week=WEEK,
            weeks=[WEEK],
            weekday=WeekDay.MONDAY,
            start_time=830,
            duration=3,
            collisions=2,
            session_ids=[first, second],
            subject_labels=[ES, IA],
        ),
    ]
    assert TeacherDAO(seeded_db).get_conflicting_slots() == []
    assert ClassDAO(seeded_db).get_conflicting_slots() == []


def test_each_double_booked_room_gets_its_own_conflict(seeded_db: Session) -> None:
    in_a = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    in_b = [_seed(seeded_db, 3, 830, rooms=(ROOM_B,)), _seed(seeded_db, 4, 900, rooms=(ROOM_B,))]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [
        (conflict.room_id, conflict.room_name, conflict.session_ids) for conflict in conflicts
    ] == [
        (ROOM_A, "B101", in_a),
        (ROOM_B, "B102", in_b),
    ]


def test_session_in_two_rooms_conflicts_only_in_the_double_booked_one(seeded_db: Session) -> None:
    in_both = _seed(seeded_db, 1, 830, rooms=(ROOM_A, ROOM_B))
    in_b = _seed(seeded_db, 2, 900, rooms=(ROOM_B,))

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.room_id, conflict.session_ids) for conflict in conflicts] == [
        (ROOM_B, [in_both, in_b]),
    ]


def test_two_sessions_sharing_two_rooms_conflict_in_each_room(seeded_db: Session) -> None:
    sessions = [
        _seed(seeded_db, 1, 830, rooms=(ROOM_A, ROOM_B)),
        _seed(seeded_db, 2, 900, rooms=(ROOM_A, ROOM_B)),
    ]

    conflicts = RoomDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.room_id, conflict.session_ids) for conflict in conflicts] == [
        (ROOM_A, sessions),
        (ROOM_B, sessions),
    ]


# ---------------------------------------------------------------------------
# -- Teachers
# ---------------------------------------------------------------------------


def test_teacher_in_two_rooms_at_once_is_a_teacher_conflict_only(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 830)
    second = _seed(seeded_db, 2, 900, rooms=(ROOM_B,), class_subjects=((CLASS_B, SUBJECT_B),))

    assert TeacherDAO(seeded_db).get_conflicting_slots() == [
        TeacherConflict(
            teacher_id=TEACHER_A,
            teacher_number=1,
            teacher_acronym="AA",
            teacher_name="Ada Alpha",
            week=WEEK,
            weeks=[WEEK],
            weekday=WeekDay.MONDAY,
            start_time=830,
            duration=3,
            collisions=2,
            session_ids=[first, second],
            subject_labels=[ES, IA],
        ),
    ]
    assert RoomDAO(seeded_db).get_conflicting_slots() == []
    assert ClassDAO(seeded_db).get_conflicting_slots() == []


def test_each_double_booked_teacher_gets_its_own_conflict(seeded_db: Session) -> None:
    with_a = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    with_b = [
        _seed(seeded_db, 3, 830, teachers=(TEACHER_B,)),
        _seed(seeded_db, 4, 900, teachers=(TEACHER_B,)),
    ]

    conflicts = TeacherDAO(seeded_db).get_conflicting_slots()

    assert [
        (
            conflict.teacher_id,
            conflict.teacher_number,
            conflict.teacher_acronym,
            conflict.teacher_name,
            conflict.session_ids,
        )
        for conflict in conflicts
    ] == [
        (TEACHER_A, 1, "AA", "Ada Alpha", with_a),
        (TEACHER_B, 2, "BB", "Bruno Beta", with_b),
    ]


def test_session_with_two_teachers_conflicts_only_for_the_double_booked_one(
    seeded_db: Session,
) -> None:
    with_both = _seed(seeded_db, 1, 830, teachers=(TEACHER_A, TEACHER_B))
    with_b = _seed(seeded_db, 2, 900, teachers=(TEACHER_B,))

    conflicts = TeacherDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.teacher_id, conflict.session_ids) for conflict in conflicts] == [
        (TEACHER_B, [with_both, with_b]),
    ]


# ---------------------------------------------------------------------------
# -- Classes
# ---------------------------------------------------------------------------


def test_class_with_two_sessions_at_once_is_a_class_conflict_only(seeded_db: Session) -> None:
    first = _seed(seeded_db, 1, 830)
    second = _seed(
        seeded_db,
        2,
        900,
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_A, SUBJECT_B),),
    )

    assert ClassDAO(seeded_db).get_conflicting_slots() == [
        ClassConflict(
            class_id=CLASS_A,
            class_code="1LEIC01",
            week=WEEK,
            weeks=[WEEK],
            weekday=WeekDay.MONDAY,
            start_time=830,
            duration=3,
            collisions=2,
            session_ids=[first, second],
            subject_labels=[ES, IA],
        ),
    ]
    assert RoomDAO(seeded_db).get_conflicting_slots() == []
    assert TeacherDAO(seeded_db).get_conflicting_slots() == []


def test_each_overbooked_class_gets_its_own_conflict(seeded_db: Session) -> None:
    of_a = [_seed(seeded_db, 1, 830), _seed(seeded_db, 2, 900)]
    of_b = [
        _seed(seeded_db, 3, 830, class_subjects=((CLASS_B, SUBJECT_B),)),
        _seed(seeded_db, 4, 900, class_subjects=((CLASS_B, SUBJECT_B),)),
    ]

    conflicts = ClassDAO(seeded_db).get_conflicting_slots()

    assert [
        (conflict.class_id, conflict.class_code, conflict.session_ids) for conflict in conflicts
    ] == [
        (CLASS_A, "1LEIC01", of_a),
        (CLASS_B, "1LEIC02", of_b),
    ]


def test_session_shared_by_two_classes_conflicts_only_for_the_overbooked_class(
    seeded_db: Session,
) -> None:
    shared = _seed(seeded_db, 1, 830, class_subjects=((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_B)))
    of_b = _seed(seeded_db, 2, 900, class_subjects=((CLASS_B, SUBJECT_B),))

    conflicts = ClassDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.class_id, conflict.session_ids) for conflict in conflicts] == [
        (CLASS_B, [shared, of_b]),
    ]


# ---------------------------------------------------------------------------
# -- Subject labels
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("dao", [RoomDAO, TeacherDAO])
def test_conflict_lists_the_subject_of_every_class_in_its_sessions(
    seeded_db: Session,
    dao: ConflictDAO,
) -> None:
    _seed(seeded_db, 1, 830, class_subjects=((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_B)))
    _seed(seeded_db, 2, 900)

    (conflict,) = dao(seeded_db).get_conflicting_slots()

    assert conflict.subject_labels == [ES, IA]


@pytest.mark.parametrize("dao", ALL_DAOS)
def test_subject_shared_by_the_sessions_is_listed_once(
    seeded_db: Session,
    dao: ConflictDAO,
) -> None:
    _seed(seeded_db, 1, 830)
    _seed(seeded_db, 2, 900)

    (conflict,) = dao(seeded_db).get_conflicting_slots()

    assert conflict.subject_labels == [IA]


@pytest.mark.parametrize("dao", [RoomDAO, TeacherDAO])
def test_session_without_classes_adds_no_subject_label(
    seeded_db: Session,
    dao: ConflictDAO,
) -> None:
    _seed(seeded_db, 1, 830, class_subjects=())
    _seed(seeded_db, 2, 900, class_subjects=((CLASS_B, SUBJECT_B),))

    (conflict,) = dao(seeded_db).get_conflicting_slots()

    assert conflict.subject_labels == [ES]


@pytest.mark.parametrize("dao", [RoomDAO, TeacherDAO])
def test_conflict_between_sessions_without_classes_has_no_subject_labels(
    seeded_db: Session,
    dao: ConflictDAO,
) -> None:
    first = _seed(seeded_db, 1, 830, class_subjects=())
    second = _seed(seeded_db, 2, 900, class_subjects=())

    (conflict,) = dao(seeded_db).get_conflicting_slots()

    assert (conflict.session_ids, conflict.subject_labels) == ([first, second], [])


def test_subject_of_a_session_outside_the_window_is_not_listed(seeded_db: Session) -> None:
    _seed(seeded_db, 1, 830)
    _seed(seeded_db, 2, 900)
    # Same room and day, after the window.
    _seed(seeded_db, 3, 1400, class_subjects=((CLASS_B, SUBJECT_B),))

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert conflict.subject_labels == [IA]


def test_recurring_conflict_lists_the_subjects_of_every_week(seeded_db: Session) -> None:
    _seed(seeded_db, 1, 830)
    _seed(seeded_db, 2, 900)
    _seed(seeded_db, 3, 830, week=WEEK_2)
    _seed(seeded_db, 4, 900, week=WEEK_2, class_subjects=((CLASS_B, SUBJECT_B),))

    (conflict,) = RoomDAO(seeded_db).get_conflicting_slots()

    assert conflict.subject_labels == [ES, IA]


def test_class_conflict_lists_only_that_class_subjects(seeded_db: Session) -> None:
    # Both classes sit in both sessions, each for its own subject.
    for number, start_time in enumerate((830, 900), start=1):
        _seed(
            seeded_db,
            number,
            start_time,
            class_subjects=((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_B)),
        )

    conflicts = ClassDAO(seeded_db).get_conflicting_slots()

    assert [(conflict.class_code, conflict.subject_labels) for conflict in conflicts] == [
        ("1LEIC01", [IA]),
        ("1LEIC02", [ES]),
    ]
