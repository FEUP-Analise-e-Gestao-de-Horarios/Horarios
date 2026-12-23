"""Unit tests for :class:`src.exporter.graph.ExportGraph`.

No database: every graph is built from in-memory data with the shape production
feeds it. A scenario states how each changed session was booked in the initial
database and how it is booked now; the helpers below derive from that both the
changes as ``SessionDAO.get_changes_only`` reports them (32-character hex ids,
stored weekday names, ISO week strings, full relation rows) and the complete
snapshots ``ExportSnapshotDAO`` loads (``UUID``, ``WeekDay``, ``datetime.date``),
so the two always agree. Loading them from real databases is covered in
``tests/integration/test_export_graph_pipeline.py``.
"""

import datetime
import uuid
from collections import defaultdict
from typing import Any, NamedTuple

import pytest

from src.exporter.graph import ExportGraph
from src.exporter.graph_types import ResourceMovement, TimeMovement, TimePlacement
from src.projects.projects_db.schemas.weekday import WeekDay

WEEK_1 = datetime.date(2026, 1, 5)
WEEK_2 = datetime.date(2026, 1, 12)
WEEK_3 = datetime.date(2026, 1, 19)


def uid(value: int) -> uuid.UUID:
    """Return a deterministic UUID for a small integer."""
    return uuid.UUID(int=value)


class Room(NamedTuple):
    id: uuid.UUID
    name: str


class Teacher(NamedTuple):
    id: uuid.UUID
    number: int
    acronym: str
    name: str


class Class(NamedTuple):
    id: uuid.UUID
    code: str
    shift: int


class Subject(NamedTuple):
    id: uuid.UUID
    number: int
    code: str
    acronym: str
    name: str


B101 = Room(uid(0x31), "B101")
B102 = Room(uid(0x32), "B102")
B103 = Room(uid(0x33), "B103")
ADA = Teacher(uid(0x41), 1, "AA", "Ada Alpha")
BRUNO = Teacher(uid(0x42), 2, "BB", "Bruno Beta")
CARLA = Teacher(uid(0x43), 3, "CC", "Carla Gama")
LEIC01 = Class(uid(0x51), "1LEIC01", 1)
LEIC02 = Class(uid(0x52), "1LEIC02", 2)
LEIC03 = Class(uid(0x53), "1LEIC03", 3)
LEIC04 = Class(uid(0x54), "1LEIC04", 4)
IA = Subject(uid(0x61), 1, "IA001", "IA", "Inteligencia Artificial")
ES = Subject(uid(0x62), 2, "ES001", "ES", "Engenharia de Software")

# Changed sessions, named by the id the exporter knows them by: A < B < C < D.
A, B, C, D = (uid(number).hex for number in (1, 2, 3, 4))
BLOCK_X = uid(0xB1)
BLOCK_Y = uid(0xB2)


class Booking(NamedTuple):
    """When a session takes place and what it uses, in one of the two databases."""

    start_time: int
    duration: int = 2
    weekday: WeekDay = WeekDay.MONDAY
    week: datetime.date = WEEK_1
    rooms: tuple[Room, ...] = ()
    teachers: tuple[Teacher, ...] = ()
    classes: tuple[Class, ...] = ()
    subject: Subject = IA
    type: str = "T"


class Change(NamedTuple):
    """One changed session: its booking in the initial database and its current one."""

    session_id: str
    block_id: uuid.UUID
    initial: Booking
    current: Booking


def block_of(session_id: str) -> uuid.UUID:
    """The recurring block of a session that was not given one: a block of its own."""
    return uid(0xB000 + int(session_id, 16))


def changed(
    session_id: str,
    initial: Booking,
    *,
    block: uuid.UUID | None = None,
    **edits: Any,
) -> Change:
    """Session ``session_id`` was booked as ``initial`` and has had ``edits`` applied since."""
    return Change(session_id, block or block_of(session_id), initial, initial._replace(**edits))


def room_row(room: Room) -> dict[str, Any]:
    return {
        "room_id": room.id.hex,
        "room_name": room.name,
        "room_type": "Anf",
        "room_size": "Grandes",
        "room_seats": "99",
    }


def teacher_row(teacher: Teacher) -> dict[str, Any]:
    return {
        "teacher_id": teacher.id.hex,
        "teacher_number": teacher.number,
        "teacher_acronym": teacher.acronym,
        "teacher_name": teacher.name,
    }


def class_subject_row(class_: Class, subject: Subject) -> dict[str, Any]:
    return {
        "class_id": class_.id.hex,
        "class_code": class_.code,
        "class_shift": class_.shift,
        "subject_id": subject.id.hex,
        "subject_number": subject.number,
        "subject_code": subject.code,
        "subject_acronym": subject.acronym,
        "subject_name": subject.name,
    }


def diff(initial: Booking, current: Booking) -> dict[str, Any]:
    """The changes between two bookings, as ``SessionDAO.get_changes_only`` reports them."""
    columns = {
        "week": (initial.week.isoformat(), current.week.isoformat()),
        "weekday": (initial.weekday.name, current.weekday.name),
        "start_time": (initial.start_time, current.start_time),
        "duration": (initial.duration, current.duration),
        "type": (initial.type, current.type),
    }
    relations = {
        "rooms": (
            [room_row(room) for room in initial.rooms],
            [room_row(room) for room in current.rooms],
        ),
        "teachers": (
            [teacher_row(teacher) for teacher in initial.teachers],
            [teacher_row(teacher) for teacher in current.teachers],
        ),
        "class_subjects": (
            [class_subject_row(class_, initial.subject) for class_ in initial.classes],
            [class_subject_row(class_, current.subject) for class_ in current.classes],
        ),
    }

    changes: dict[str, Any] = {
        column: {"old": old, "new": new} for column, (old, new) in columns.items() if old != new
    }
    for field, (old_rows, new_rows) in relations.items():
        added = [row for row in new_rows if row not in old_rows]
        removed = [row for row in old_rows if row not in new_rows]
        if added or removed:
            changes[field] = {"added": added, "removed": removed}
    return changes


def snapshot(session_id: str, block_id: uuid.UUID, booking: Booking) -> dict[str, Any]:
    """One session as ``ExportSnapshotDAO.get_session_snapshots`` returns it."""
    rooms = sorted(booking.rooms, key=lambda room: room.name)
    teachers = sorted(booking.teachers, key=lambda teacher: teacher.number)
    classes = sorted(booking.classes, key=lambda class_: class_.code)
    subject = booking.subject
    return {
        "id": uuid.UUID(hex=session_id),
        "start_time": booking.start_time,
        "duration": booking.duration,
        "weekday": booking.weekday,
        "week": booking.week,
        "original_block_id": block_id,
        "room_ids": tuple(room.id.hex for room in rooms),
        "rooms": [room.name for room in rooms],
        "room_details": tuple(room_row(room) for room in rooms),
        "teacher_ids": tuple(teacher.id.hex for teacher in teachers),
        "teachers": tuple(
            {"number": teacher.number, "name": teacher.name, "acronym": teacher.acronym}
            for teacher in teachers
        ),
        "class_ids": tuple(sorted(class_.id.hex for class_ in classes)),
        "classes": [class_.code for class_ in classes],
        "subjects": (
            ({"name": subject.name, "acronym": subject.acronym, "code": subject.code},)
            if classes
            else ()
        ),
    }


def export_graph(
    *changes: Change,
    unchanged_weeks: dict[uuid.UUID, list[datetime.date]] | None = None,
) -> ExportGraph:
    """Build the graph for the given changed sessions.

    Each block runs in the initial weeks of its changed sessions, plus ``unchanged_weeks``.
    """
    block_weeks: dict[uuid.UUID, set[datetime.date]] = defaultdict(set)
    for change in changes:
        block_weeks[change.block_id].add(change.initial.week)
    for block_id, weeks in (unchanged_weeks or {}).items():
        block_weeks[block_id].update(weeks)

    return ExportGraph(
        {change.session_id: diff(change.initial, change.current) for change in changes},
        {
            change.session_id: snapshot(change.session_id, change.block_id, change.current)
            for change in changes
        },
        {
            change.session_id: snapshot(change.session_id, change.block_id, change.initial)
            for change in changes
        },
        {block_id: sorted(weeks) for block_id, weeks in block_weeks.items()},
    )


def build_steps(graph: ExportGraph) -> list[dict[str, Any]]:
    """Build the modification steps and dump them as the JSON the API returns."""
    return [step.model_dump(mode="json") for step in graph.build_modification_steps()]


type Plan = list[tuple[str, list[str], list[str], dict[str, list[str]]]]


def plan(*changes: Change) -> Plan:
    """Type, sessions, prerequisites and the resource kinds behind them, for each step in order."""
    return [
        (step["type"], step["session_ids"], step["dependencies"], step["dependency_conflicts"])
        for step in build_steps(export_graph(*changes))
    ]


def order(*changes: Change) -> list[str]:
    """The changed sessions in the order their steps come out."""
    return [
        session_id
        for step in build_steps(export_graph(*changes))
        for session_id in step["session_ids"]
    ]


# ---------------------------------------------------------------------------
# -- A single changed session
# ---------------------------------------------------------------------------


def test_no_changes_produce_no_steps() -> None:
    assert ExportGraph({}, {}, {}, {}).build_modification_steps() == []


def test_time_move_produces_one_step_describing_the_session_as_it_was() -> None:
    initial = Booking(830, rooms=(B101,), teachers=(ADA,), classes=(LEIC01,))

    steps = build_steps(export_graph(changed(A, initial, start_time=1000)))

    assert steps == [
        {
            "type": "move",
            "original_block_id": "00000000-0000-0000-0000-00000000b001",
            "session_ids": ["00000000000000000000000000000001"],
            "weeks": ["2026-01-05"],
            "week_range": {"start": "2026-01-05", "end": "2026-01-05", "contiguous": True},
            "applies_to_all_weeks": True,
            "modifications": {"start_time": {"old": 830, "new": 1000}},
            "dependencies": [],
            "dependency_conflicts": {},
            "session": {
                "id": "00000000-0000-0000-0000-000000000001",
                "original_block_id": "00000000-0000-0000-0000-00000000b001",
                "start_time": 830,
                "duration": 2,
                "weekday": "monday",
                "week": "2026-01-05",
                "rooms": ["B101"],
                "room_details": [
                    {
                        "room_id": "00000000000000000000000000000031",
                        "room_name": "B101",
                        "room_type": "Anf",
                        "room_size": "Grandes",
                        "room_seats": "99",
                    },
                ],
                "teachers": [{"number": 1, "name": "Ada Alpha", "acronym": "AA"}],
                "classes": ["1LEIC01"],
                "subjects": [{"name": "Inteligencia Artificial", "acronym": "IA", "code": "IA001"}],
            },
        },
    ]


def test_every_changed_field_is_listed_in_the_modifications() -> None:
    initial = Booking(830, rooms=(B101,), teachers=(ADA,), classes=(LEIC01,))

    (step,) = build_steps(
        export_graph(
            changed(
                A,
                initial,
                start_time=1000,
                duration=3,
                week=WEEK_2,
                type="TP",
                rooms=(B102,),
                teachers=(BRUNO,),
                classes=(LEIC02,),
                subject=ES,
            ),
        ),
    )

    assert step["modifications"] == {
        "start_time": {"old": 830, "new": 1000},
        "duration": {"old": 2, "new": 3},
        "week": {"old": "2026-01-05", "new": "2026-01-12"},
        "type": {"old": "T", "new": "TP"},
        "rooms": {"added": [room_row(B102)], "removed": [room_row(B101)]},
        "teachers": {"added": [teacher_row(BRUNO)], "removed": [teacher_row(ADA)]},
        "class_subjects": {
            "added": [class_subject_row(LEIC02, ES)],
            "removed": [class_subject_row(LEIC01, IA)],
        },
    }


def test_change_of_neither_time_nor_resources_vacates_nothing() -> None:
    # B moves next to A in the same class; A is not going anywhere, so B does not wait for it.
    steps = build_steps(
        export_graph(
            changed(A, Booking(830, classes=(LEIC01,)), type="TP"),
            changed(B, Booking(1600, classes=(LEIC01,)), start_time=830),
        ),
    )

    assert [(step["type"], step["session_ids"], step["dependencies"]) for step in steps] == [
        ("move", [A], []),
        ("move", [B], []),
    ]
    assert steps[0]["modifications"] == {"type": {"old": "T", "new": "TP"}}


def test_steps_are_the_same_every_time_they_are_built() -> None:
    graph = export_graph(
        changed(A, Booking(830, rooms=(B101,)), start_time=1000),
        changed(B, Booking(1000, rooms=(B101,)), start_time=830),
    )

    assert build_steps(graph) == build_steps(graph)


# ---------------------------------------------------------------------------
# -- Slots a session vacates
# ---------------------------------------------------------------------------

R1, R2, R3 = B101.id.hex, B102.id.hex, B103.id.hex

# The old placement comes from the diff (week as text), the new one from the snapshot.
OLD_PLACEMENT = TimePlacement(time_slots=(510, 540), weekday=WeekDay.MONDAY, week="2026-01-05")
STAYED = TimeMovement(
    old=OLD_PLACEMENT,
    new=TimePlacement(time_slots=(510, 540), weekday=WeekDay.MONDAY, week=WEEK_1),
    changed=False,
)
MOVED = TimeMovement(
    old=OLD_PLACEMENT,
    new=TimePlacement(time_slots=(600, 630), weekday=WeekDay.TUESDAY, week=WEEK_2),
    changed=True,
)


@pytest.mark.parametrize(
    ("time", "old", "new", "vacated"),
    [
        pytest.param(MOVED, (R1, R2), (R1, R2), {R1, R2}, id="moved-resources-kept"),
        pytest.param(MOVED, (R1,), (R2,), {R1}, id="moved-resource-swapped"),
        pytest.param(MOVED, (R1, R2), (R1, R3), {R1, R2}, id="moved-one-of-two-swapped"),
        pytest.param(MOVED, (R1,), (R1, R2), {R1}, id="moved-resource-gained"),
        pytest.param(MOVED, (R1, R2), (R1,), {R1, R2}, id="moved-resource-dropped"),
        pytest.param(MOVED, (), (R1,), set(), id="moved-first-resource-gained"),
        pytest.param(MOVED, (), (), set(), id="moved-no-resources"),
        pytest.param(
            MOVED,
            (R1, R2),
            (),
            {R1, R2},
            marks=pytest.mark.xfail(
                strict=True,
                reason="a session left with no resource of a kind vacates nothing",
            ),
            id="moved-every-resource-dropped",
        ),
        pytest.param(STAYED, (R1, R2), (R1, R2), set(), id="stayed-resources-kept"),
        pytest.param(STAYED, (R1,), (R2,), {R1}, id="stayed-resource-swapped"),
        pytest.param(STAYED, (R1, R2), (R1, R3), {R2}, id="stayed-one-of-two-swapped"),
        pytest.param(STAYED, (R1, R2), (R1,), {R2}, id="stayed-resource-dropped"),
        pytest.param(STAYED, (), (R1,), set(), id="stayed-first-resource-gained"),
        pytest.param(STAYED, (), (), set(), id="stayed-no-resources"),
        pytest.param(
            STAYED,
            (R1,),
            (R1, R2),
            set(),
            marks=pytest.mark.xfail(
                strict=True,
                reason="a session that only gained a resource vacates the ones it kept",
            ),
            id="stayed-resource-gained",
        ),
        pytest.param(
            STAYED,
            (R1, R2),
            (),
            {R1, R2},
            marks=pytest.mark.xfail(
                strict=True,
                reason="a session left with no resource of a kind vacates nothing",
            ),
            id="stayed-every-resource-dropped",
        ),
    ],
)
def test_vacated_slots_are_the_old_slots_of_every_resource_the_session_leaves(
    time: TimeMovement,
    old: tuple[str, ...],
    new: tuple[str, ...],
    vacated: set[str],
) -> None:
    nodes = ExportGraph.get_vacated_nodes(ResourceMovement(old=old, new=new), time)

    assert nodes == {
        (resource, slot, "monday", "2026-01-05") for resource in vacated for slot in (510, 540)
    }


# ---------------------------------------------------------------------------
# -- Dependencies between changed sessions
# ---------------------------------------------------------------------------


def test_session_moving_into_a_vacated_slot_depends_on_the_session_leaving_it() -> None:
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1400),
        changed(B, Booking(1000, rooms=(B101,)), start_time=830),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: ["room"]}),
    ]


@pytest.mark.parametrize(
    ("shared", "kinds"),
    [
        pytest.param({"rooms": (B101,)}, ["room"], id="room"),
        pytest.param({"teachers": (ADA,)}, ["teacher"], id="teacher"),
        pytest.param({"classes": (LEIC01,)}, ["class"], id="class"),
        pytest.param(
            {"rooms": (B101,), "teachers": (ADA,)},
            ["room", "teacher"],
            id="room-and-teacher",
        ),
        pytest.param(
            {"rooms": (B101,), "teachers": (ADA,), "classes": (LEIC01,)},
            ["class", "room", "teacher"],
            id="all-three",
        ),
    ],
)
def test_dependency_names_every_kind_of_resource_behind_it(
    shared: dict[str, Any],
    kinds: list[str],
) -> None:
    assert plan(
        changed(A, Booking(830, **shared), start_time=1400),
        changed(B, Booking(1000, **shared), start_time=830),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: kinds}),
    ]


@pytest.mark.parametrize(
    "edits",
    [
        {"start_time": 1100},
        {"weekday": WeekDay.TUESDAY},
        {"week": WEEK_2},
        {"duration": 2},
    ],
)
def test_each_kind_of_time_change_vacates_the_old_slot(edits: dict[str, Any]) -> None:
    # A held 08:30-10:30; B moves into 09:30-10:30, which every one of these changes frees.
    assert plan(
        changed(A, Booking(830, duration=4, rooms=(B101,)), **edits),
        changed(B, Booking(1600, rooms=(B101,)), start_time=930),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: ["room"]}),
    ]


@pytest.mark.parametrize(
    ("edits", "dependencies"),
    [
        pytest.param({"start_time": 730}, [], id="ends-as-the-vacated-slot-starts"),
        pytest.param({"start_time": 800}, [A], id="overlaps-its-first-half-hour"),
        pytest.param({"start_time": 900}, [A], id="overlaps-its-last-half-hour"),
        pytest.param({"start_time": 930}, [], id="starts-as-the-vacated-slot-ends"),
        pytest.param({"start_time": 830, "weekday": WeekDay.TUESDAY}, [], id="another-day"),
        pytest.param({"start_time": 830, "week": WEEK_2}, [], id="another-week"),
        pytest.param({"start_time": 830, "rooms": (B102,)}, [], id="another-room"),
    ],
)
def test_dependency_needs_the_same_resource_at_an_overlapping_time(
    edits: dict[str, Any],
    dependencies: list[str],
) -> None:
    # A leaves room B101 on Monday 08:30-09:30.
    steps = plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1400),
        changed(B, Booking(1600, rooms=(B101,)), **edits),
    )

    assert [(session_ids, needs) for _type, session_ids, needs, _kinds in steps] == [
        ([A], []),
        ([B], dependencies),
    ]


def test_chain_of_moves_lists_only_the_direct_prerequisite() -> None:
    assert plan(
        changed(A, Booking(1130, rooms=(B101,)), start_time=1000),
        changed(B, Booking(1000, rooms=(B101,)), start_time=830),
        changed(C, Booking(830, rooms=(B101,)), start_time=1400),
    ) == [
        ("move", [C], [], {}),
        ("move", [B], [C], {C: ["room"]}),
        ("move", [A], [B], {B: ["room"]}),
    ]


def test_session_taking_slots_from_two_others_depends_on_both() -> None:
    # A takes room B101 from B and teacher Ada from C.
    assert plan(
        changed(A, Booking(1600, rooms=(B101,), teachers=(ADA,)), start_time=830),
        changed(C, Booking(830, rooms=(B102,), teachers=(ADA,)), start_time=1400),
        changed(B, Booking(830, rooms=(B101,)), start_time=1400),
    ) == [
        ("move", [B], [], {}),
        ("move", [C], [], {}),
        ("move", [A], [B, C], {B: ["room"], C: ["teacher"]}),
    ]


def test_two_sessions_can_depend_on_the_same_vacating_session() -> None:
    # A frees 08:30-10:30; B takes the first hour of it and C the second.
    assert plan(
        changed(A, Booking(830, duration=4, rooms=(B101,)), start_time=1400),
        changed(B, Booking(1600, rooms=(B101,)), start_time=830),
        changed(C, Booking(1700, rooms=(B101,)), start_time=930),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: ["room"]}),
        ("move", [C], [A], {A: ["room"]}),
    ]


def test_session_overlapping_its_own_old_slot_does_not_depend_on_itself() -> None:
    assert plan(changed(A, Booking(830, rooms=(B101,)), start_time=900)) == [
        ("move", [A], [], {}),
    ]


@pytest.mark.parametrize("a_listed_first", [True, False])
def test_session_still_on_part_of_its_old_slot_does_not_hide_who_else_took_it(
    a_listed_first: bool,
) -> None:
    # A shifts to 09:00-10:00, still covering 09:00-09:30, where B joins the same class.
    a = changed(A, Booking(830, classes=(LEIC01,)), start_time=900)
    b = changed(B, Booking(1600, duration=1, classes=(LEIC01,)), start_time=900)

    assert plan(*((a, b) if a_listed_first else (b, a))) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: ["class"]}),
    ]


@pytest.mark.parametrize(
    ("field", "kept", "taken", "kind"),
    [
        ("rooms", B101, B102, "room"),
        ("teachers", ADA, BRUNO, "teacher"),
        ("classes", LEIC01, LEIC02, "class"),
    ],
)
def test_session_changing_resource_without_moving_vacates_the_one_it_left(
    field: str,
    kept: Any,
    taken: Any,
    kind: str,
) -> None:
    assert plan(
        changed(A, Booking(830, **{field: (kept,)}), **{field: (taken,)}),
        changed(B, Booking(1400, **{field: (kept,)}), start_time=830),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: [kind]}),
    ]


def test_session_given_a_vacated_room_without_moving_depends_on_the_session_leaving_it() -> None:
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1400),
        changed(B, Booking(830, rooms=(B102,)), rooms=(B101, B102)),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: ["room"]}),
    ]


def test_session_extended_over_a_vacated_slot_depends_on_the_session_leaving_it() -> None:
    # A grows from 08:30-09:30 to 08:30-10:30, over the hour B leaves.
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), duration=4),
        changed(B, Booking(930, rooms=(B101,)), start_time=1400),
    ) == [
        ("move", [B], [], {}),
        ("move", [A], [B], {B: ["room"]}),
    ]


def test_moved_session_does_not_vacate_a_room_it_only_gained() -> None:
    # A was never in B102 at 08:30, so B taking it then has nothing to wait for.
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1400, rooms=(B101, B102)),
        changed(B, Booking(1600, rooms=(B102,)), start_time=830),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [], {}),
    ]


def test_moved_session_vacates_a_room_it_also_dropped() -> None:
    assert plan(
        changed(A, Booking(830, rooms=(B101, B102)), start_time=1400, rooms=(B101,)),
        changed(B, Booking(1600, rooms=(B102,)), start_time=830),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: ["room"]}),
    ]


@pytest.mark.parametrize(
    ("field", "first", "second", "kind"),
    [
        ("rooms", B101, B102, "room"),
        ("teachers", ADA, BRUNO, "teacher"),
        ("classes", LEIC01, LEIC02, "class"),
    ],
)
def test_session_with_several_resources_of_a_kind_vacates_each_of_them(
    field: str,
    first: Any,
    second: Any,
    kind: str,
) -> None:
    assert plan(
        changed(A, Booking(830, **{field: (first, second)}), start_time=1400),
        changed(B, Booking(1600, **{field: (first,)}), start_time=830),
        changed(C, Booking(1700, **{field: (second,)}), start_time=830),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [A], {A: [kind]}),
        ("move", [C], [A], {A: [kind]}),
    ]


def test_replacing_the_subject_of_a_class_does_not_vacate_the_class() -> None:
    assert plan(
        changed(A, Booking(830, classes=(LEIC01,), subject=IA), subject=ES),
        changed(B, Booking(1600, classes=(LEIC01,)), start_time=830),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [], {}),
    ]


def test_changed_session_without_a_current_snapshot_neither_blocks_nor_waits() -> None:
    # A would take the slot B leaves, as C does, but only C is known to be there now.
    changes = (
        changed(A, Booking(1000, rooms=(B101,)), start_time=830),
        changed(B, Booking(830, rooms=(B101,)), start_time=1400),
        changed(C, Booking(1000, rooms=(B101,)), start_time=830),
    )
    graph = ExportGraph(
        {change.session_id: diff(change.initial, change.current) for change in changes},
        {
            change.session_id: snapshot(change.session_id, change.block_id, change.current)
            for change in changes
            if change.session_id != A
        },
        {
            change.session_id: snapshot(change.session_id, change.block_id, change.initial)
            for change in changes
        },
        {change.block_id: [WEEK_1] for change in changes},
    )

    steps = build_steps(graph)

    assert [(step["type"], step["session_ids"], step["dependencies"]) for step in steps] == [
        ("move", [A], []),
        ("move", [B], []),
        ("move", [C], [B]),
    ]


# ---------------------------------------------------------------------------
# -- Exchanges
# ---------------------------------------------------------------------------


def test_two_sessions_swapping_time_slots_are_an_exchange() -> None:
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1000),
        changed(B, Booking(1000, rooms=(B101,)), start_time=830),
    ) == [
        ("exchange", [A], [B], {B: ["room"]}),
        ("exchange", [B], [A], {A: ["room"]}),
    ]


@pytest.mark.parametrize(
    ("a_slot", "b_slot"),
    [
        pytest.param({"weekday": WeekDay.MONDAY}, {"weekday": WeekDay.TUESDAY}, id="days"),
        pytest.param({"week": WEEK_1}, {"week": WEEK_2}, id="weeks"),
        pytest.param(
            {"start_time": 830, "weekday": WeekDay.MONDAY, "week": WEEK_1},
            {"start_time": 1400, "weekday": WeekDay.WEDNESDAY, "week": WEEK_2},
            id="time-day-and-week",
        ),
    ],
)
def test_swap_across_days_and_weeks_is_an_exchange(
    a_slot: dict[str, Any],
    b_slot: dict[str, Any],
) -> None:
    base = Booking(830, rooms=(B101,))

    assert plan(
        changed(A, base._replace(**a_slot), **b_slot),
        changed(B, base._replace(**b_slot), **a_slot),
    ) == [
        ("exchange", [A], [B], {B: ["room"]}),
        ("exchange", [B], [A], {A: ["room"]}),
    ]


def test_sessions_swapping_rooms_at_the_same_time_are_an_exchange() -> None:
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), rooms=(B102,)),
        changed(B, Booking(830, rooms=(B102,)), rooms=(B101,)),
    ) == [
        ("exchange", [A], [B], {B: ["room"]}),
        ("exchange", [B], [A], {A: ["room"]}),
    ]


def test_each_side_of_an_exchange_names_the_resource_it_waits_for() -> None:
    # B takes the room A leaves at 08:30; A takes the teacher B leaves at 10:00.
    assert plan(
        changed(
            A,
            Booking(830, rooms=(B101,), teachers=(ADA,)),
            start_time=1000,
            rooms=(B102,),
            teachers=(BRUNO,),
        ),
        changed(
            B,
            Booking(1000, rooms=(B103,), teachers=(BRUNO,)),
            start_time=830,
            rooms=(B101,),
            teachers=(CARLA,),
        ),
    ) == [
        ("exchange", [A], [B], {B: ["teacher"]}),
        ("exchange", [B], [A], {A: ["room"]}),
    ]


def test_cycle_that_does_not_land_on_the_old_slots_is_two_moves() -> None:
    # B takes A's 08:30, but A lands on 10:30, half an hour into what B left at 10:00.
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1030),
        changed(B, Booking(1000, rooms=(B101,)), start_time=830),
    ) == [
        ("move", [A], [B], {B: ["room"]}),
        ("move", [B], [A], {A: ["room"]}),
    ]


def test_swap_of_start_times_between_sessions_of_different_lengths_is_two_moves() -> None:
    assert plan(
        changed(A, Booking(830, duration=2, rooms=(B101,)), start_time=1100),
        changed(B, Booking(1100, duration=4, rooms=(B101,)), start_time=830),
    ) == [
        ("move", [A], [B], {B: ["room"]}),
        ("move", [B], [A], {A: ["room"]}),
    ]


def test_three_sessions_rotating_through_each_others_slots_are_an_exchange() -> None:
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1000),
        changed(B, Booking(1000, rooms=(B101,)), start_time=1130),
        changed(C, Booking(1130, rooms=(B101,)), start_time=830),
    ) == [
        ("exchange", [A], [B], {B: ["room"]}),
        ("exchange", [B], [C], {C: ["room"]}),
        ("exchange", [C], [A], {A: ["room"]}),
    ]


def test_three_session_cycle_with_one_session_off_the_old_slots_is_three_moves() -> None:
    # C lands on 09:00 instead of the 08:30 A left.
    assert plan(
        changed(A, Booking(830, rooms=(B101,)), start_time=1000),
        changed(B, Booking(1000, rooms=(B101,)), start_time=1130),
        changed(C, Booking(1130, rooms=(B101,)), start_time=900),
    ) == [
        ("move", [A], [B], {B: ["room"]}),
        ("move", [B], [C], {C: ["room"]}),
        ("move", [C], [A], {A: ["room"]}),
    ]


def test_sessions_swapping_times_without_a_shared_resource_are_independent_moves() -> None:
    assert plan(
        changed(
            A,
            Booking(830, rooms=(B101,), teachers=(ADA,), classes=(LEIC01,)),
            start_time=1000,
        ),
        changed(
            B,
            Booking(1000, rooms=(B102,), teachers=(BRUNO,), classes=(LEIC02,)),
            start_time=830,
        ),
    ) == [
        ("move", [A], [], {}),
        ("move", [B], [], {}),
    ]


def test_session_waiting_for_one_side_of_an_exchange_comes_after_it_as_a_move() -> None:
    # B and C swap slots in room B101; A takes teacher Ada at the 08:30 that B leaves.
    changes = (
        changed(A, Booking(1600, rooms=(B102,), teachers=(ADA,)), start_time=830),
        changed(B, Booking(830, rooms=(B101,), teachers=(ADA,)), start_time=1000),
        changed(C, Booking(1000, rooms=(B101,), teachers=(BRUNO,)), start_time=830),
    )

    assert plan(*changes) == [
        ("exchange", [B], [C], {C: ["room"]}),
        ("exchange", [C], [B], {B: ["room"]}),
        ("move", [A], [B], {B: ["teacher"]}),
    ]
    assert export_graph(*changes).get_graph_ordered_modifications() == [
        (B, "exchange"),
        (C, "exchange"),
        (A, "move"),
    ]


def test_recurring_block_is_an_exchange_when_it_swaps_slots_in_one_of_its_weeks() -> None:
    # Block X moves to 10:00 in both weeks; only in week 1 does block Y come the other way.
    assert plan(
        changed(A, Booking(830, week=WEEK_1, rooms=(B101,)), block=BLOCK_X, start_time=1000),
        changed(B, Booking(830, week=WEEK_2, rooms=(B101,)), block=BLOCK_X, start_time=1000),
        changed(C, Booking(1000, week=WEEK_1, rooms=(B101,)), block=BLOCK_Y, start_time=830),
    ) == [
        ("exchange", [A, B], [C], {C: ["room"]}),
        ("exchange", [C], [A], {A: ["room"]}),
    ]


# ---------------------------------------------------------------------------
# -- Order of the steps
# ---------------------------------------------------------------------------


def on(weekday: WeekDay, *classes: Class) -> Booking:
    """A booking on a day of its own, so that it interacts with no other session."""
    return Booking(830, weekday=weekday, classes=classes)


def test_prerequisite_comes_first_even_when_class_and_id_order_say_otherwise() -> None:
    assert order(
        changed(A, Booking(1000, rooms=(B101,), classes=(LEIC01,)), start_time=830),
        changed(B, Booking(830, rooms=(B101,), classes=(LEIC02,)), start_time=1400),
    ) == [B, A]


def test_independent_steps_without_shared_classes_follow_class_code_order() -> None:
    assert order(
        changed(A, on(WeekDay.MONDAY, LEIC03), start_time=1400),
        changed(B, on(WeekDay.TUESDAY, LEIC01), start_time=1400),
        changed(C, on(WeekDay.WEDNESDAY, LEIC02), start_time=1400),
    ) == [B, C, A]


def test_step_sharing_a_class_with_the_previous_one_comes_before_class_code_order() -> None:
    # After A (classes 01 and 03), C (class 03) is preferred to B (class 02).
    assert order(
        changed(A, on(WeekDay.MONDAY, LEIC01, LEIC03), start_time=1400),
        changed(B, on(WeekDay.TUESDAY, LEIC02), start_time=1400),
        changed(C, on(WeekDay.WEDNESDAY, LEIC03), start_time=1400),
    ) == [A, C, B]


def test_step_sharing_the_most_classes_with_the_previous_one_comes_next() -> None:
    # After A, C shares two classes with it and B only one.
    assert order(
        changed(A, on(WeekDay.MONDAY, LEIC01, LEIC02, LEIC03), start_time=1400),
        changed(B, on(WeekDay.TUESDAY, LEIC01, LEIC04), start_time=1400),
        changed(C, on(WeekDay.WEDNESDAY, LEIC02, LEIC03), start_time=1400),
    ) == [A, C, B]


def test_steps_of_the_same_classes_follow_session_id_order_however_they_are_listed() -> None:
    assert order(
        changed(C, on(WeekDay.WEDNESDAY, LEIC01), start_time=1400),
        changed(A, on(WeekDay.MONDAY, LEIC01), start_time=1400),
        changed(B, on(WeekDay.TUESDAY, LEIC01), start_time=1400),
    ) == [A, B, C]


def test_dependency_order_wins_over_class_continuity() -> None:
    # C shares class 01 with A, but has to wait for B to leave room B101.
    assert order(
        changed(A, on(WeekDay.TUESDAY, LEIC01), start_time=1400),
        changed(B, Booking(830, rooms=(B101,), classes=(LEIC02,)), start_time=1400),
        changed(C, Booking(1000, rooms=(B101,), classes=(LEIC01,)), start_time=830),
    ) == [A, B, C]


def test_step_freed_by_its_prerequisite_still_queues_by_class() -> None:
    # B can go once A has left room B101, but C (class 02) sorts before B (class 03).
    assert order(
        changed(A, Booking(830, rooms=(B101,), classes=(LEIC01,)), start_time=1400),
        changed(B, Booking(1000, rooms=(B101,), classes=(LEIC03,)), start_time=830),
        changed(C, on(WeekDay.TUESDAY, LEIC02), start_time=1400),
    ) == [A, C, B]


def test_sessions_of_an_exchange_are_ordered_by_class_before_id() -> None:
    assert order(
        changed(A, Booking(830, rooms=(B101,), classes=(LEIC02,)), start_time=1000),
        changed(B, Booking(1000, rooms=(B101,), classes=(LEIC01,)), start_time=830),
    ) == [B, A]


def test_exchange_counts_the_classes_of_all_its_sessions_for_class_continuity() -> None:
    # A (class 01) and B (class 03) swap; D shares class 03 with that exchange, C nothing.
    assert order(
        changed(A, Booking(830, rooms=(B101,), classes=(LEIC01,)), start_time=1000),
        changed(B, Booking(1000, rooms=(B101,), classes=(LEIC03,)), start_time=830),
        changed(C, on(WeekDay.TUESDAY, LEIC02), start_time=1400),
        changed(D, on(WeekDay.WEDNESDAY, LEIC03), start_time=1400),
    ) == [A, B, D, C]


# ---------------------------------------------------------------------------
# -- Recurring blocks
# ---------------------------------------------------------------------------


def weekly(week: datetime.date, start_time: int = 830) -> Booking:
    """The booking of one week of a recurring block held in room B101."""
    return Booking(start_time, week=week, rooms=(B101,))


def test_block_changed_alike_in_all_its_weeks_is_one_step() -> None:
    (step,) = build_steps(
        export_graph(
            changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
            changed(B, weekly(WEEK_2), block=BLOCK_X, start_time=1000),
            changed(C, weekly(WEEK_3), block=BLOCK_X, start_time=1000),
        ),
    )

    assert step["type"] == "move"
    assert step["original_block_id"] == str(BLOCK_X)
    assert step["session_ids"] == [A, B, C]
    assert step["weeks"] == ["2026-01-05", "2026-01-12", "2026-01-19"]
    assert step["week_range"] == {"start": "2026-01-05", "end": "2026-01-19", "contiguous": True}
    assert step["applies_to_all_weeks"] is True
    assert step["modifications"] == {"start_time": {"old": 830, "new": 1000}}


def test_block_changed_in_some_of_its_weeks_does_not_apply_to_all_weeks() -> None:
    (step,) = build_steps(
        export_graph(
            changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
            changed(B, weekly(WEEK_2), block=BLOCK_X, start_time=1000),
            unchanged_weeks={BLOCK_X: [WEEK_3]},
        ),
    )

    assert step["session_ids"] == [A, B]
    assert step["weeks"] == ["2026-01-05", "2026-01-12"]
    assert step["week_range"] == {"start": "2026-01-05", "end": "2026-01-12", "contiguous": True}
    assert step["applies_to_all_weeks"] is False


@pytest.mark.parametrize(
    ("unchanged_weeks", "applies_to_all_weeks"),
    [
        pytest.param([WEEK_2], False, id="skipping-a-week-of-the-block"),
        pytest.param([], True, id="block-that-runs-every-other-week"),
    ],
)
def test_weeks_with_a_gap_are_not_a_contiguous_range(
    unchanged_weeks: list[datetime.date],
    applies_to_all_weeks: bool,
) -> None:
    (step,) = build_steps(
        export_graph(
            changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
            changed(B, weekly(WEEK_3), block=BLOCK_X, start_time=1000),
            unchanged_weeks={BLOCK_X: unchanged_weeks},
        ),
    )

    assert step["weeks"] == ["2026-01-05", "2026-01-19"]
    assert step["week_range"] == {"start": "2026-01-05", "end": "2026-01-19", "contiguous": False}
    assert step["applies_to_all_weeks"] is applies_to_all_weeks


def test_weeks_of_a_block_changed_differently_are_separate_steps() -> None:
    steps = build_steps(
        export_graph(
            changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
            changed(B, weekly(WEEK_2), block=BLOCK_X, start_time=1100),
        ),
    )

    assert [
        (step["session_ids"], step["weeks"], step["applies_to_all_weeks"], step["modifications"])
        for step in steps
    ] == [
        ([A], ["2026-01-05"], False, {"start_time": {"old": 830, "new": 1000}}),
        ([B], ["2026-01-12"], False, {"start_time": {"old": 830, "new": 1100}}),
    ]


def test_blocks_changed_alike_are_not_merged_into_one_step() -> None:
    steps = build_steps(
        export_graph(
            changed(A, Booking(830), block=BLOCK_X, start_time=1000),
            changed(B, Booking(830), block=BLOCK_Y, start_time=1000),
        ),
    )

    assert [(step["original_block_id"], step["session_ids"]) for step in steps] == [
        (str(BLOCK_X), [A]),
        (str(BLOCK_Y), [B]),
    ]


def test_grouped_step_lists_its_sessions_by_week_and_shows_the_earliest() -> None:
    (step,) = build_steps(
        export_graph(
            changed(A, weekly(WEEK_2), block=BLOCK_X, start_time=1000),
            changed(B, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
        ),
    )

    assert step["session_ids"] == [B, A]
    assert step["weeks"] == ["2026-01-05", "2026-01-12"]
    assert step["session"]["id"] == str(uuid.UUID(B))
    assert step["session"]["week"] == "2026-01-05"


def test_grouping_does_not_depend_on_the_order_the_changed_fields_are_recorded_in() -> None:
    first = changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000, duration=3)
    second = changed(B, weekly(WEEK_2), block=BLOCK_X, start_time=1000, duration=3)
    graph = export_graph(first, second)
    reordered = ExportGraph(
        {**graph.changes, B: dict(reversed(graph.changes[B].items()))},
        graph.current_sessions,
        graph.initial_sessions,
        graph.original_block_weeks,
    )

    assert list(reordered.changes[A]) != list(reordered.changes[B])
    assert [step["session_ids"] for step in build_steps(reordered)] == [[A, B]]


def test_session_moved_to_another_week_reports_the_week_change() -> None:
    (step,) = build_steps(export_graph(changed(A, weekly(WEEK_1), week=WEEK_2)))

    assert step["weeks"] == ["2026-01-05"]
    assert step["modifications"] == {"week": {"old": "2026-01-05", "new": "2026-01-12"}}


def test_grouped_step_leaves_out_the_week_change_of_its_sessions() -> None:
    # Each week of the block moves to 10:00 of the following week.
    (step,) = build_steps(
        export_graph(
            changed(A, weekly(WEEK_1), block=BLOCK_X, week=WEEK_2, start_time=1000),
            changed(B, weekly(WEEK_2), block=BLOCK_X, week=WEEK_3, start_time=1000),
        ),
    )

    assert step["session_ids"] == [A, B]
    assert step["weeks"] == ["2026-01-05", "2026-01-12"]
    assert step["modifications"] == {"start_time": {"old": 830, "new": 1000}}


def test_grouped_step_does_not_depend_on_its_own_sessions() -> None:
    # The block moves one week later: A lands on the slot B leaves in week 2.
    (step,) = build_steps(
        export_graph(
            changed(A, weekly(WEEK_1), block=BLOCK_X, week=WEEK_2),
            changed(B, weekly(WEEK_2), block=BLOCK_X, week=WEEK_3),
        ),
    )

    assert step["session_ids"] == [A, B]
    assert step["dependencies"] == []
    assert step["dependency_conflicts"] == {}


def test_grouped_step_depends_on_the_prerequisites_of_all_its_sessions() -> None:
    # In each week block X moves into the 10:00 slot that block Y leaves.
    assert plan(
        changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
        changed(B, weekly(WEEK_2), block=BLOCK_X, start_time=1000),
        changed(C, weekly(WEEK_1, 1000), block=BLOCK_Y, start_time=1400),
        changed(D, weekly(WEEK_2, 1000), block=BLOCK_Y, start_time=1400),
    ) == [
        ("move", [C, D], [], {}),
        ("move", [A, B], [C, D], {C: ["room"], D: ["room"]}),
    ]


@pytest.mark.xfail(
    strict=True,
    reason="a grouped step is placed at its first session, ahead of what its later weeks wait for",
)
def test_grouped_step_comes_after_everything_its_sessions_wait_for() -> None:
    # Only in week 2 does block X move into a slot that C has to leave first.
    assert plan(
        changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
        changed(B, weekly(WEEK_2), block=BLOCK_X, start_time=1000),
        changed(C, weekly(WEEK_2, 1000), start_time=1400),
    ) == [
        ("move", [C], [], {}),
        ("move", [A, B], [C], {C: ["room"]}),
    ]


def test_blocks_swapping_slots_in_every_week_are_two_exchange_steps() -> None:
    assert plan(
        changed(A, weekly(WEEK_1), block=BLOCK_X, start_time=1000),
        changed(B, weekly(WEEK_2), block=BLOCK_X, start_time=1000),
        changed(C, weekly(WEEK_1, 1000), block=BLOCK_Y, start_time=830),
        changed(D, weekly(WEEK_2, 1000), block=BLOCK_Y, start_time=830),
    ) == [
        ("exchange", [A, B], [C, D], {C: ["room"], D: ["room"]}),
        ("exchange", [C, D], [A, B], {A: ["room"], B: ["room"]}),
    ]


# ---------------------------------------------------------------------------
# -- Week range
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("weeks", "start", "end", "contiguous"),
    [
        pytest.param(["2026-01-05"], "2026-01-05", "2026-01-05", True, id="one-week"),
        pytest.param(
            ["2026-01-05", "2026-01-12", "2026-01-19"],
            "2026-01-05",
            "2026-01-19",
            True,
            id="consecutive-weeks",
        ),
        pytest.param(
            ["2026-01-05", "2026-01-12", "2026-01-26"],
            "2026-01-05",
            "2026-01-26",
            False,
            id="one-gap-among-consecutive-weeks",
        ),
        pytest.param(
            ["2026-01-05", "2026-01-11"],
            "2026-01-05",
            "2026-01-11",
            False,
            id="six-days-apart",
        ),
        pytest.param(
            ["2026-01-05", "2026-01-13"],
            "2026-01-05",
            "2026-01-13",
            False,
            id="eight-days-apart",
        ),
        pytest.param([WEEK_1, WEEK_2], "2026-01-05", "2026-01-12", True, id="dates"),
        pytest.param([], None, None, False, id="no-weeks"),
    ],
)
def test_week_range_is_contiguous_when_every_week_follows_the_previous_by_seven_days(
    weeks: list[datetime.date | str],
    start: str | None,
    end: str | None,
    contiguous: bool,
) -> None:
    assert ExportGraph.build_week_range(weeks) == {
        "start": start,
        "end": end,
        "contiguous": contiguous,
    }
