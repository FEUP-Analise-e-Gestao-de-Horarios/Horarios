"""Integration tests for ``DatabaseDiffDAO``.

The exporter reads the baseline (initial) database by attaching it to the
connection of the current (general) one, then compares tables across the two.
SQLite allows only a handful of attached databases per connection and
connections are pooled, so the attachment must be released when the block
ends, whether or not it failed.

The row and column diffs are generic, so besides the project's own tables they
are run on two tables that exist only here: one whose names are only legal when
quoted, and one with a composite primary key.
"""

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Column, Integer, Table, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.orm import Session as DBSession

from src.projects.projects_db.dao import DatabaseDiffDAO
from src.projects.projects_db.models import Room, Session, SessionClassSubject
from src.projects.projects_db.paths import initial_db
from tests.factories import make_room
from tests.integration._export_seed import (
    CLASS_A,
    CLASS_B,
    ROOM_A,
    ROOM_B,
    SUBJECT_A,
    seed_reference_data,
    seed_session,
    uid,
)


class _ScratchBase(DeclarativeBase):
    """Keeps the test-only tables out of the project's own metadata."""


class Stock(_ScratchBase):
    """Composite-key table; every name is an SQL keyword, legal only when quoted."""

    __tablename__ = "order"

    group: Mapped[str] = mapped_column(primary_key=True)
    index: Mapped[int] = mapped_column(primary_key=True)
    limit: Mapped[int | None]
    check: Mapped[str | None]


# A name may hold anything once quoted, a double quote and SQL included.
AWKWARD_TABLE = 'shelf "A"; DROP TABLE rooms; --'
AWKWARD_COLUMN = 'in "stock"; DROP TABLE rooms; --'

awkward = Table(
    AWKWARD_TABLE,
    _ScratchBase.metadata,
    Column("select", Integer, primary_key=True),
    Column(AWKWARD_COLUMN, Integer, key="stock"),
)


@pytest.fixture
def scratch_dbs(export_dbs):
    """``export_dbs`` with the test-only tables created in both databases."""
    for db in (export_dbs.initial, export_dbs.general):
        _ScratchBase.metadata.create_all(db.get_bind())
    return export_dbs


def _attached(session: DBSession) -> list[str]:
    """Names of the databases attached to the session's connection."""
    return [row[1] for row in session.execute(text("PRAGMA database_list"))]


def _by(rows: list[dict[str, Any]], column: str) -> list[dict[str, Any]]:
    """Rows sorted by one column: the diff queries promise no order."""
    return sorted(rows, key=lambda row: row[column])


def _session_row(number: int, start_time: int) -> dict[str, Any]:
    """The stored ``sessions`` row of a session seeded by ``_seed_session``."""
    return {
        "id": uid(number).hex,
        "week": "2026-01-05",
        "weekday": "MONDAY",
        "start_time": start_time,
        "duration": 2,
        "type": "T",
        "original_block_id": uid(number + 100).hex,
    }


def _seed_session(db: DBSession, number: int, start_time: int, **fields: Any) -> None:
    seed_session(
        db,
        session_id=uid(number),
        start_time=start_time,
        original_block_id=uid(number + 100),
        **fields,
    )


# ---------------------------------------------------------------------------
# -- attached_db
# ---------------------------------------------------------------------------


def test_alias_reaches_the_other_database_inside_the_block(export_dbs) -> None:
    seed_reference_data(export_dbs.initial)
    _seed_session(export_dbs.initial, 100, 830)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        assert alias in _attached(export_dbs.general)
        count = export_dbs.general.scalar(text(f'SELECT COUNT(*) FROM "{alias}".sessions'))

    assert count == 1


def test_alias_is_eight_lowercase_letters(export_dbs) -> None:
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        pass

    assert re.fullmatch(r"[a-z]{8}", alias)


def test_database_is_detached_after_the_block(export_dbs) -> None:
    dao = DatabaseDiffDAO(export_dbs.general)
    before = _attached(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        pass

    assert alias not in _attached(export_dbs.general)
    assert _attached(export_dbs.general) == before


def test_database_is_detached_when_the_block_raises(export_dbs) -> None:
    dao = DatabaseDiffDAO(export_dbs.general)
    before = _attached(export_dbs.general)

    # More failures than SQLite allows attached databases: none may be left behind.
    for _ in range(12):
        with pytest.raises(RuntimeError), dao.attached_db(initial_db(export_dbs.project_id)):
            raise RuntimeError("boom")

    assert _attached(export_dbs.general) == before


def test_database_is_detached_when_a_query_in_the_block_fails(export_dbs) -> None:
    dao = DatabaseDiffDAO(export_dbs.general)
    before = _attached(export_dbs.general)

    with (
        pytest.raises(OperationalError, match="no such table"),
        dao.attached_db(initial_db(export_dbs.project_id)) as alias,
    ):
        export_dbs.general.execute(text(f'SELECT * FROM "{alias}".missing_table'))

    assert _attached(export_dbs.general) == before


def test_database_can_be_attached_again_after_the_block(export_dbs) -> None:
    seed_reference_data(export_dbs.initial)
    dao = DatabaseDiffDAO(export_dbs.general)
    before = _attached(export_dbs.general)
    counts = []

    for _ in range(2):
        with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
            counts.append(export_dbs.general.scalar(text(f'SELECT COUNT(*) FROM "{alias}".rooms')))

    assert counts == [2, 2]
    assert _attached(export_dbs.general) == before


def test_path_with_spaces_and_quotes_is_attached(export_dbs, tmp_path: Path) -> None:
    other_path = tmp_path / 'it\'s a "baseline" copy.db'
    with closing(sqlite3.connect(other_path)) as other:
        other.execute("CREATE TABLE marker (value TEXT)")
        other.execute("INSERT INTO marker VALUES ('found')")
        other.commit()
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(str(other_path)) as alias:
        value = export_dbs.general.scalar(text(f'SELECT value FROM "{alias}".marker'))

    assert value == "found"


# ---------------------------------------------------------------------------
# -- get_added_removed_records
# ---------------------------------------------------------------------------


def test_whole_rows_are_compared_by_default(export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
    # Session 100 keeps room A; 102 exists only in the baseline, 103 only now.
    _seed_session(export_dbs.initial, 100, 830)
    _seed_session(export_dbs.general, 100, 830)
    _seed_session(export_dbs.initial, 102, 1600)
    _seed_session(export_dbs.general, 103, 1700, rooms=(ROOM_B,))
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        records = dao.get_added_removed_records(alias, "session_rooms")

    assert records == {
        "added": [{"session_id": uid(103).hex, "room_id": ROOM_B.hex}],
        "removed": [{"session_id": uid(102).hex, "room_id": ROOM_A.hex}],
    }


def test_a_row_that_differs_in_any_column_is_both_added_and_removed(export_dbs) -> None:
    for db, start_time in ((export_dbs.initial, 830), (export_dbs.general, 1000)):
        seed_reference_data(db)
        _seed_session(db, 100, start_time)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        records = dao.get_added_removed_records(alias, "sessions")

    assert records == {"added": [_session_row(100, 1000)], "removed": [_session_row(100, 830)]}


def test_columns_limit_what_is_compared_and_returned(export_dbs) -> None:
    for db, start_time in ((export_dbs.initial, 830), (export_dbs.general, 1000)):
        seed_reference_data(db)
        _seed_session(db, 100, start_time)
    _seed_session(export_dbs.initial, 102, 1600)
    _seed_session(export_dbs.general, 103, 1700)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        ids_only = dao.get_added_removed_records(alias, "sessions", columns=["id"])
        ids_and_times = dao.get_added_removed_records(
            alias,
            "sessions",
            columns=["id", "start_time"],
        )

    # Compared by id alone, the moved session 100 is the same row on both sides.
    assert ids_only == {"added": [{"id": uid(103).hex}], "removed": [{"id": uid(102).hex}]}
    assert _by(ids_and_times["added"], "id") == [
        {"id": uid(100).hex, "start_time": 1000},
        {"id": uid(103).hex, "start_time": 1700},
    ]
    assert _by(ids_and_times["removed"], "id") == [
        {"id": uid(100).hex, "start_time": 830},
        {"id": uid(102).hex, "start_time": 1600},
    ]


def test_identical_tables_have_no_added_or_removed_rows(export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        _seed_session(db, 100, 830)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        tables = ("sessions", "session_rooms", "rooms")
        records = [dao.get_added_removed_records(alias, table) for table in tables]

    assert records == [{"added": [], "removed": []}] * 3


def test_empty_tables_have_no_added_or_removed_rows(export_dbs) -> None:
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        records = dao.get_added_removed_records(alias, "sessions")

    assert records == {"added": [], "removed": []}


def test_null_matches_null_and_differs_from_a_value(export_dbs) -> None:
    def row(number: int, type_: str | None) -> dict[str, Any]:
        return {
            "id": uid(number).hex,
            "name": f"R{number}",
            "type": type_,
            "size": None,
            "seats": "40",
        }

    # Room 1 has no type on either side; room 2 gains one and room 3 loses its own.
    for db, types in (
        (export_dbs.initial, (None, None, "Anf")),
        (export_dbs.general, (None, "Lab", None)),
    ):
        for number, type_ in enumerate(types, start=1):
            make_room(db, id=uid(number), name=f"R{number}", type=type_, size=None, seats="40")
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        records = dao.get_added_removed_records(alias, "rooms")

    assert _by(records["added"], "id") == [row(2, "Lab"), row(3, None)]
    assert _by(records["removed"], "id") == [row(2, None), row(3, "Anf")]


def test_rows_equal_in_the_compared_columns_count_as_one(export_dbs) -> None:
    make_room(export_dbs.initial, id=uid(1), name="R1", type="Anf")
    make_room(export_dbs.general, id=uid(1), name="R1", type="Anf")
    # A second "Anf" room is nothing new by type alone; two "Lab" rooms are one new type.
    make_room(export_dbs.general, id=uid(2), name="R2", type="Anf")
    make_room(export_dbs.general, id=uid(3), name="R3", type="Lab")
    make_room(export_dbs.general, id=uid(4), name="R4", type="Lab")
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        records = dao.get_added_removed_records(alias, "rooms", columns=["type"])

    assert records == {"added": [{"type": "Lab"}], "removed": []}


def test_table_and_column_names_are_quoted(scratch_dbs) -> None:
    for db, stock in ((scratch_dbs.initial, 5), (scratch_dbs.general, 7)):
        db.execute(awkward.insert().values(select=1, stock=stock))
        make_room(db, id=uid(1), name="R1", commit=False)
        db.commit()
    dao = DatabaseDiffDAO(scratch_dbs.general)

    with dao.attached_db(initial_db(scratch_dbs.project_id)) as alias:
        whole_rows = dao.get_added_removed_records(alias, AWKWARD_TABLE)
        one_column = dao.get_added_removed_records(alias, AWKWARD_TABLE, columns=[AWKWARD_COLUMN])
        both_columns = dao.get_added_removed_records(
            alias,
            AWKWARD_TABLE,
            columns=[AWKWARD_COLUMN, "select"],
        )
        rooms_left = scratch_dbs.general.scalar(text("SELECT COUNT(*) FROM rooms"))

    assert whole_rows == {
        "added": [{"select": 1, AWKWARD_COLUMN: 7}],
        "removed": [{"select": 1, AWKWARD_COLUMN: 5}],
    }
    assert one_column == {"added": [{AWKWARD_COLUMN: 7}], "removed": [{AWKWARD_COLUMN: 5}]}
    assert both_columns == whole_rows
    assert rooms_left == 1


INVALID_ALIASES = [
    "",
    "1abc",
    "two words",
    "semi;colon",
    "dash-ed",
    'quo"te',
    "main.sessions",
    "trailing\n",
    "x; DROP TABLE rooms; --",
]


@pytest.mark.parametrize("alias", INVALID_ALIASES)
def test_alias_that_is_not_an_identifier_is_rejected(export_dbs, alias: str) -> None:
    dao = DatabaseDiffDAO(export_dbs.general)

    with pytest.raises(ValueError, match="valid SQLite identifiers"):
        dao.get_added_removed_records(alias, "rooms")
    with pytest.raises(ValueError, match="valid SQLite identifiers"):
        dao.get_changes_only(Room, alias)


@pytest.mark.parametrize("alias", ["_Base_2", "B", "baseline99"])
def test_alias_of_letters_digits_and_underscores_is_accepted(export_dbs, alias: str) -> None:
    make_room(export_dbs.initial, id=uid(1), name="R1", type="Anf")
    make_room(export_dbs.general, id=uid(1), name="R1", type="Lab")
    make_room(export_dbs.general, id=uid(2), name="R2")
    export_dbs.general.execute(
        text(f'ATTACH DATABASE :path AS "{alias}"'),
        {"path": str(initial_db(export_dbs.project_id))},
    )
    dao = DatabaseDiffDAO(export_dbs.general)

    records = dao.get_added_removed_records(alias, "rooms", columns=["id"])
    changes = dao.get_changes_only(Room, alias)

    assert records == {"added": [{"id": uid(2).hex}], "removed": []}
    assert changes == {uid(1).hex: {"type": {"old": "Anf", "new": "Lab"}}}


# ---------------------------------------------------------------------------
# -- get_changes_only
# ---------------------------------------------------------------------------


def test_changed_columns_are_reported_with_old_and_new_values(export_dbs) -> None:
    for db, start_time in ((export_dbs.initial, 830), (export_dbs.general, 1000)):
        seed_reference_data(db)
        _seed_session(db, 100, start_time)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Session, alias)

    # Only the column that differs is listed: "old" is the attached database's value.
    assert changes == {uid(100).hex: {"start_time": {"old": 830, "new": 1000}}}


def test_every_changed_column_of_every_changed_row_is_reported(export_dbs) -> None:
    make_room(export_dbs.initial, id=uid(1), name="R1", type="Anf", size="Grandes", seats="99")
    make_room(export_dbs.general, id=uid(1), name="R1b", type="Lab", size="Grandes", seats="24")
    make_room(export_dbs.initial, id=uid(2), name="R2", type="Anf", size="Grandes", seats="99")
    make_room(export_dbs.general, id=uid(2), name="R2", type="Anf", size="Pequenas", seats="99")
    make_room(export_dbs.initial, id=uid(3), name="R3", type="Anf", size="Grandes", seats="99")
    make_room(export_dbs.general, id=uid(3), name="R3", type="Anf", size="Grandes", seats="99")
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Room, alias)

    assert changes == {
        uid(1).hex: {
            "name": {"old": "R1", "new": "R1b"},
            "type": {"old": "Anf", "new": "Lab"},
            "seats": {"old": "99", "new": "24"},
        },
        uid(2).hex: {"size": {"old": "Grandes", "new": "Pequenas"}},
    }


def test_rows_on_one_side_only_are_not_changes(export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
    # The same session under two ids: a changed key is a removed row and an added one.
    seed_session(
        export_dbs.initial,
        session_id=uid(102),
        start_time=1600,
        original_block_id=uid(200),
    )
    seed_session(
        export_dbs.general,
        session_id=uid(103),
        start_time=1600,
        original_block_id=uid(200),
    )
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Session, alias)

    assert changes == {}


def test_identical_tables_have_no_changes(export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        _seed_session(db, 100, 830)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        assert dao.get_changes_only(Session, alias) == {}
        assert dao.get_changes_only(Room, alias) == {}


def test_empty_tables_have_no_changes(export_dbs) -> None:
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Session, alias)

    assert changes == {}


def test_a_change_to_or_from_null_is_detected(export_dbs) -> None:
    # Room 1 gains a type it did not have; room 2 loses its size.
    make_room(export_dbs.initial, id=uid(1), name="R1", type=None, size="Grandes")
    make_room(export_dbs.general, id=uid(1), name="R1", type="Lab", size="Grandes")
    make_room(export_dbs.initial, id=uid(2), name="R2", type="Anf", size="Grandes")
    make_room(export_dbs.general, id=uid(2), name="R2", type="Anf", size=None)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Room, alias)

    assert changes == {
        uid(1).hex: {"type": {"old": None, "new": "Lab"}},
        uid(2).hex: {"size": {"old": "Grandes", "new": None}},
    }


def test_null_on_both_sides_is_not_a_change(export_dbs) -> None:
    # Room 1 is identical, NULLs included; room 2 differs in its seats only.
    make_room(export_dbs.initial, id=uid(1), name="R1", type=None, size=None, seats=None)
    make_room(export_dbs.general, id=uid(1), name="R1", type=None, size=None, seats=None)
    make_room(export_dbs.initial, id=uid(2), name="R2", type=None, size=None, seats="40")
    make_room(export_dbs.general, id=uid(2), name="R2", type=None, size=None, seats="60")
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Room, alias)

    assert changes == {uid(2).hex: {"seats": {"old": "40", "new": "60"}}}


def test_model_with_only_key_columns_has_no_changes(export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
    # Every column of the link table is part of its key: a different class is another row.
    _seed_session(export_dbs.initial, 100, 830, class_subjects=((CLASS_A, SUBJECT_A),))
    _seed_session(export_dbs.general, 100, 830, class_subjects=((CLASS_B, SUBJECT_A),))
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(SessionClassSubject, alias)

    assert changes == {}


def test_composite_key_rows_are_keyed_by_a_tuple_in_key_order(scratch_dbs) -> None:
    scratch_dbs.initial.add_all(
        [
            Stock(group="fruit", index=1, limit=5, check="ok"),
            Stock(group="fruit", index=2, limit=5, check="ok"),
            Stock(group="nuts", index=1, limit=5, check=None),
            Stock(group="nuts", index=3, limit=5, check="ok"),
        ],
    )
    scratch_dbs.general.add_all(
        [
            Stock(group="fruit", index=1, limit=7, check="ok"),
            Stock(group="fruit", index=2, limit=5, check="ok"),
            Stock(group="nuts", index=1, limit=None, check="low"),
            Stock(group="nuts", index=2, limit=5, check="ok"),
        ],
    )
    scratch_dbs.initial.commit()
    scratch_dbs.general.commit()
    dao = DatabaseDiffDAO(scratch_dbs.general)

    with dao.attached_db(initial_db(scratch_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Stock, alias)

    # ("nuts", 3) and ("nuts", 2) share half a key only: they are different rows.
    assert changes == {
        ("fruit", 1): {"limit": {"old": 5, "new": 7}},
        ("nuts", 1): {
            "limit": {"old": 5, "new": None},
            "check": {"old": None, "new": "low"},
        },
    }
