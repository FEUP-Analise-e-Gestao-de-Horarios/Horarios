"""Integration tests for ``DatabaseDiffDAO``.

The exporter reads the baseline (initial) database by attaching it to the
connection of the current (general) one, then compares tables across the two.
SQLite allows only a handful of attached databases per connection and
connections are pooled, so the attachment must be released when the block
ends, whether or not it failed.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session as DBSession

from src.projects.projects_db.dao import DatabaseDiffDAO
from src.projects.projects_db.models import Room, Session
from src.projects.projects_db.paths import initial_db
from tests.integration._export_seed import (
    ROOM_A,
    ROOM_B,
    seed_reference_data,
    seed_session,
    uid,
)


def _attached(session: DBSession) -> list[str]:
    """Names of the databases attached to the session's connection."""
    return [row[1] for row in session.execute(text("PRAGMA database_list"))]


def test_alias_reaches_the_other_database_inside_the_block(export_dbs) -> None:
    seed_reference_data(export_dbs.initial)
    seed_session(
        export_dbs.initial,
        session_id=uid(100),
        start_time=830,
        original_block_id=uid(200),
    )
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        assert alias in _attached(export_dbs.general)
        count = export_dbs.general.scalar(text(f'SELECT COUNT(*) FROM "{alias}".sessions'))

    assert count == 1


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


# ---------------------------------------------------------------------------
# -- get_added_removed_records
# ---------------------------------------------------------------------------


def _seed_baseline_and_edits(export_dbs) -> None:
    """Seed a moved session, plus one session only in each database.

    Session 100 exists in both databases with a different start time. Session
    102 (room A) exists only in the initial database and session 103 (room B)
    only in the general one.
    """
    for db, start_time in ((export_dbs.initial, 830), (export_dbs.general, 1000)):
        seed_reference_data(db)
        seed_session(db, session_id=uid(100), start_time=start_time, original_block_id=uid(200))
    seed_session(
        export_dbs.initial,
        session_id=uid(102),
        start_time=1600,
        original_block_id=uid(202),
    )
    seed_session(
        export_dbs.general,
        session_id=uid(103),
        start_time=1700,
        original_block_id=uid(203),
        rooms=(ROOM_B,),
    )


def test_whole_rows_are_compared_by_default(export_dbs) -> None:
    _seed_baseline_and_edits(export_dbs)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        records = dao.get_added_removed_records(alias, "session_rooms")

    assert records == {
        "added": [{"session_id": uid(103).hex, "room_id": ROOM_B.hex}],
        "removed": [{"session_id": uid(102).hex, "room_id": ROOM_A.hex}],
    }


def test_columns_limit_what_is_compared_and_returned(export_dbs) -> None:
    _seed_baseline_and_edits(export_dbs)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        whole_rows = dao.get_added_removed_records(alias, "sessions")
        ids_only = dao.get_added_removed_records(alias, "sessions", columns=["id"])

    # As whole rows, the moved session differs too, so it shows up on both sides.
    assert {row["id"] for row in whole_rows["added"]} == {uid(100).hex, uid(103).hex}
    assert {row["id"] for row in whole_rows["removed"]} == {uid(100).hex, uid(102).hex}
    # Compared by id alone, only the sessions missing from one side remain.
    assert ids_only == {"added": [{"id": uid(103).hex}], "removed": [{"id": uid(102).hex}]}


def test_column_names_are_quoted(export_dbs) -> None:
    _seed_baseline_and_edits(export_dbs)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        # The whole string is one quoted name, never SQL. SQLite reads a quoted
        # name that matches no column as a constant, so this compares nothing.
        records = dao.get_added_removed_records(
            alias,
            "sessions",
            columns=["id FROM sessions; DROP TABLE sessions; --"],
        )
        general_rows = export_dbs.general.scalar(text("SELECT COUNT(*) FROM sessions"))
        initial_rows = export_dbs.general.scalar(text(f'SELECT COUNT(*) FROM "{alias}".sessions'))

    assert records == {"added": [], "removed": []}
    assert (general_rows, initial_rows) == (2, 2)


# ---------------------------------------------------------------------------
# -- get_changes_only
# ---------------------------------------------------------------------------


def test_changed_columns_are_reported_with_old_and_new_values(export_dbs) -> None:
    _seed_baseline_and_edits(export_dbs)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Session, alias)

    # Only the column that differs is listed: "old" is the attached database's value.
    assert changes == {uid(100).hex: {"start_time": {"old": 830, "new": 1000}}}


def test_rows_on_one_side_only_are_not_changes(export_dbs) -> None:
    _seed_baseline_and_edits(export_dbs)
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Session, alias)

    # Sessions 102 and 103 each exist in a single database: they are added or
    # removed rows, reported by get_added_removed_records instead.
    assert uid(102).hex not in changes
    assert uid(103).hex not in changes


def test_identical_tables_have_no_changes(export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        seed_session(db, session_id=uid(100), start_time=830, original_block_id=uid(200))
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        assert dao.get_changes_only(Session, alias) == {}
        assert dao.get_changes_only(Room, alias) == {}


def test_a_change_to_or_from_null_is_detected(export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
    # Room A gains a type it did not have; room B loses its size.
    baseline_room = export_dbs.initial.get(Room, ROOM_A)
    current_room_a = export_dbs.general.get(Room, ROOM_A)
    current_room_b = export_dbs.general.get(Room, ROOM_B)
    assert baseline_room is not None
    assert current_room_a is not None
    assert current_room_b is not None
    new_type = current_room_a.type
    old_size = current_room_b.size
    baseline_room.type = None
    current_room_b.size = None
    export_dbs.initial.commit()
    export_dbs.general.commit()
    dao = DatabaseDiffDAO(export_dbs.general)

    with dao.attached_db(initial_db(export_dbs.project_id)) as alias:
        changes = dao.get_changes_only(Room, alias)

    assert new_type is not None
    assert old_size is not None
    assert changes == {
        ROOM_A.hex: {"type": {"old": None, "new": new_type}},
        ROOM_B.hex: {"size": {"old": old_size, "new": None}},
    }
