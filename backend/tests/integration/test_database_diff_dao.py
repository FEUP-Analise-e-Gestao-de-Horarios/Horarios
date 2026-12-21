"""Integration tests for ``DatabaseDiffDAO.attached_db``.

The exporter reads the baseline (initial) database by attaching it to the
connection of the current (general) one. SQLite allows only a handful of
attached databases per connection and connections are pooled, so the
attachment must be released when the block ends, whether or not it failed.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from src.projects.projects_db.dao import DatabaseDiffDAO
from src.projects.projects_db.paths import initial_db
from tests.integration._export_seed import seed_reference_data, seed_session, uid


def _attached(session: Session) -> list[str]:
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
