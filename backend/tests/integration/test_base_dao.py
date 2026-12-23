"""Integration tests for the generic ``BaseDAO`` helpers against a real project database.

``get``, ``get_multiple`` and ``delete_by_id`` are exercised through the concrete
DAOs that inherit them: ``RoomDAO`` for a single-column UUID key and
``SessionClassSubjectDAO`` for a composite key.
"""

import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.projects.projects_db.dao import RoomDAO, SessionClassSubjectDAO
from src.projects.projects_db.models import Room, SessionClassSubject
from tests.factories import (
    make_class,
    make_room,
    make_session,
    make_session_class_subject,
    make_subject,
    make_year,
)

ROOM_A = uuid.UUID(int=30)
ROOM_B = uuid.UUID(int=31)
ROOM_C = uuid.UUID(int=32)
UNKNOWN = uuid.UUID(int=999)

type LinkKey = tuple[uuid.UUID, uuid.UUID, uuid.UUID]


def _seed_rooms(db: Session) -> None:
    make_room(db, id=ROOM_A, name="B101", commit=False)
    make_room(db, id=ROOM_B, name="B102", commit=False)
    make_room(db, id=ROOM_C, name="B103", commit=False)
    db.commit()


def _seed_links(db: Session) -> tuple[LinkKey, LinkKey]:
    """Link one session to two classes of the same subject; return both link keys."""
    year = make_year(db, commit=False)
    subject = make_subject(db, year=year, commit=False)
    session_row = make_session(db, commit=False)
    keys: list[LinkKey] = []
    for code in ("1LEIC01", "1LEIC02"):
        class_row = make_class(db, year=year, code=code, commit=False)
        make_session_class_subject(
            db,
            session_row=session_row,
            class_row=class_row,
            subject=subject,
            commit=False,
        )
        keys.append((session_row.id, class_row.id, subject.id))
    db.commit()
    return keys[0], keys[1]


def _room_names(rooms: list[Room]) -> list[str]:
    return sorted(room.name for room in rooms)


def _stored_room_ids(db: Session) -> set[uuid.UUID]:
    return set(db.scalars(select(Room.id)))


def _stored_links(db: Session) -> set[LinkKey]:
    return {
        (link.session_id, link.class_id, link.subject_id)
        for link in db.scalars(select(SessionClassSubject))
    }


# ---------------------------------------------------------------------------
# -- get
# ---------------------------------------------------------------------------


def test_get_returns_the_row_with_that_key(project_db: Session) -> None:
    _seed_rooms(project_db)

    room = RoomDAO(project_db).get(ROOM_B)

    assert room is not None
    assert (room.id, room.name) == (ROOM_B, "B102")


def test_get_returns_none_for_an_unknown_key(project_db: Session) -> None:
    _seed_rooms(project_db)

    assert RoomDAO(project_db).get(UNKNOWN) is None


def test_get_accepts_a_composite_key(project_db: Session) -> None:
    _, second = _seed_links(project_db)

    link = SessionClassSubjectDAO(project_db).get(second)

    assert link is not None
    assert (link.session_id, link.class_id, link.subject_id) == second


@pytest.mark.parametrize(
    "reorder",
    [
        pytest.param(lambda s, c, j: (c, s, j), id="columns-out-of-order"),
        pytest.param(lambda s, c, j: (s, UNKNOWN, j), id="one-unknown-part"),
    ],
)
def test_get_returns_none_for_a_composite_key_that_matches_no_row(
    project_db: Session,
    reorder: Callable[..., LinkKey],
) -> None:
    first, _ = _seed_links(project_db)

    assert SessionClassSubjectDAO(project_db).get(reorder(*first)) is None


# ---------------------------------------------------------------------------
# -- get_multiple
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "keys",
    [
        pytest.param([ROOM_A, ROOM_C], id="uuid-objects"),
        pytest.param([ROOM_A.hex, ROOM_C.hex], id="hex-strings"),
        pytest.param([str(ROOM_A), str(ROOM_C)], id="hyphenated-strings"),
        pytest.param([ROOM_A.hex, ROOM_C], id="mixed"),
        pytest.param([ROOM_C, ROOM_A], id="reversed"),
    ],
)
def test_get_multiple_returns_exactly_the_requested_rows(
    project_db: Session,
    keys: list[uuid.UUID | str],
) -> None:
    _seed_rooms(project_db)

    rooms = RoomDAO(project_db).get_multiple(keys)

    assert _room_names(rooms) == ["B101", "B103"]


def test_get_multiple_with_no_keys_returns_nothing(project_db: Session) -> None:
    _seed_rooms(project_db)

    assert RoomDAO(project_db).get_multiple([]) == []


def test_get_multiple_skips_unknown_keys(project_db: Session) -> None:
    _seed_rooms(project_db)

    rooms = RoomDAO(project_db).get_multiple([UNKNOWN, ROOM_B, UNKNOWN.hex])

    assert _room_names(rooms) == ["B102"]


def test_get_multiple_with_only_unknown_keys_returns_nothing(project_db: Session) -> None:
    _seed_rooms(project_db)

    assert RoomDAO(project_db).get_multiple([UNKNOWN, UNKNOWN.hex]) == []


def test_get_multiple_returns_a_row_once_when_its_key_is_repeated(project_db: Session) -> None:
    _seed_rooms(project_db)

    rooms = RoomDAO(project_db).get_multiple([ROOM_B, ROOM_B.hex, str(ROOM_B), ROOM_A])

    assert _room_names(rooms) == ["B101", "B102"]


def test_get_multiple_rejects_a_model_with_a_composite_key(project_db: Session) -> None:
    first, second = _seed_links(project_db)

    with pytest.raises(ValueError, match="single-column primary keys"):
        SessionClassSubjectDAO(project_db).get_multiple([first, second])


# ---------------------------------------------------------------------------
# -- delete_by_id
# ---------------------------------------------------------------------------


def test_delete_by_id_removes_only_that_row(project_db: Session) -> None:
    _seed_rooms(project_db)

    deleted = RoomDAO(project_db).delete_by_id(ROOM_B)
    project_db.commit()

    assert deleted is True
    assert _stored_room_ids(project_db) == {ROOM_A, ROOM_C}


def test_delete_by_id_returns_false_for_an_unknown_key(project_db: Session) -> None:
    _seed_rooms(project_db)

    deleted = RoomDAO(project_db).delete_by_id(UNKNOWN)
    project_db.commit()

    assert deleted is False
    assert _stored_room_ids(project_db) == {ROOM_A, ROOM_B, ROOM_C}


def test_delete_by_id_accepts_a_composite_key(project_db: Session) -> None:
    first, second = _seed_links(project_db)

    deleted = SessionClassSubjectDAO(project_db).delete_by_id(first)
    project_db.commit()

    assert deleted is True
    assert _stored_links(project_db) == {second}


def test_delete_by_id_is_discarded_when_the_caller_rolls_back(project_db: Session) -> None:
    _seed_rooms(project_db)

    RoomDAO(project_db).delete_by_id(ROOM_B)
    project_db.rollback()

    assert _stored_room_ids(project_db) == {ROOM_A, ROOM_B, ROOM_C}
