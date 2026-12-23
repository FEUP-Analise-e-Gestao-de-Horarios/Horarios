"""Integration tests for ``ExportChecklistDAO`` against a real project database.

The DAO keeps the set of exporter work items the user has ticked, one row per
ticked ``item_key``, and leaves committing to its caller.
"""

from collections.abc import Callable

from pytest import mark, param
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.projects.projects_db.dao import ExportChecklistDAO
from src.projects.projects_db.models import ExportChecklistItem
from tests.integration._export_seed import uid

ADDED = f"added:{uid(103).hex}"
REMOVED = f"removed:{uid(102).hex}"
MODIFICATION = f"modification:{uid(100).hex},{uid(101).hex}"


def _seed(db: Session, *item_keys: str) -> None:
    """Store checklist rows in the given order, as an earlier session would have."""
    for item_key in item_keys:
        db.add(ExportChecklistItem(item_key=item_key))
        db.flush()
    db.commit()
    db.expunge_all()


def _stored_keys(db: Session) -> list[str]:
    """Every key in the checklist table, read without going through the DAO."""
    return sorted(db.scalars(select(ExportChecklistItem.item_key)))


# ---------------------------------------------------------------------------
# -- get_checked_item_keys
# ---------------------------------------------------------------------------


def test_an_empty_checklist_has_no_checked_keys(project_db: Session) -> None:
    assert ExportChecklistDAO(project_db).get_checked_item_keys() == []


def test_checked_keys_are_listed_in_sorted_order(project_db: Session) -> None:
    _seed(project_db, REMOVED, MODIFICATION, ADDED)

    assert ExportChecklistDAO(project_db).get_checked_item_keys() == [ADDED, MODIFICATION, REMOVED]


# ---------------------------------------------------------------------------
# -- set_checked: tick
# ---------------------------------------------------------------------------


def test_ticking_stores_the_key_and_returns_every_checked_key(project_db: Session) -> None:
    _seed(project_db, REMOVED)

    result = ExportChecklistDAO(project_db).set_checked(ADDED, True)
    project_db.commit()

    assert result == [ADDED, REMOVED]
    assert _stored_keys(project_db) == [ADDED, REMOVED]


def test_ticking_an_already_stored_key_keeps_one_row(project_db: Session) -> None:
    _seed(project_db, ADDED)

    result = ExportChecklistDAO(project_db).set_checked(ADDED, True)
    project_db.commit()

    assert result == [ADDED]
    assert _stored_keys(project_db) == [ADDED]


def test_ticking_the_same_key_twice_in_one_session_keeps_one_row(project_db: Session) -> None:
    dao = ExportChecklistDAO(project_db)

    dao.set_checked(ADDED, True)
    result = dao.set_checked(ADDED, True)
    project_db.commit()

    assert result == [ADDED]
    assert _stored_keys(project_db) == [ADDED]


# ---------------------------------------------------------------------------
# -- set_checked: untick
# ---------------------------------------------------------------------------


def test_unticking_removes_only_that_key(project_db: Session) -> None:
    _seed(project_db, ADDED, MODIFICATION, REMOVED)

    result = ExportChecklistDAO(project_db).set_checked(MODIFICATION, False)
    project_db.commit()

    assert result == [ADDED, REMOVED]
    assert _stored_keys(project_db) == [ADDED, REMOVED]


def test_unticking_a_key_that_is_not_stored_changes_nothing(project_db: Session) -> None:
    _seed(project_db, ADDED)

    result = ExportChecklistDAO(project_db).set_checked(REMOVED, False)
    project_db.commit()

    assert result == [ADDED]
    assert _stored_keys(project_db) == [ADDED]


@mark.parametrize(
    "other_key",
    [
        param("added:ab", id="prefix"),
        param("added:abcd", id="longer"),
        param("added:ab%", id="percent-wildcard"),
        param("added:ab_", id="underscore-wildcard"),
        param("ADDED:ABC", id="other-case"),
        param("added:abc ", id="trailing-space"),
        param("", id="empty"),
    ],
)
def test_unticking_matches_the_whole_key_exactly(project_db: Session, other_key: str) -> None:
    _seed(project_db, "added:abc")

    result = ExportChecklistDAO(project_db).set_checked(other_key, False)
    project_db.commit()

    assert result == ["added:abc"]
    assert _stored_keys(project_db) == ["added:abc"]


def test_a_key_unticked_in_this_session_can_be_ticked_again(project_db: Session) -> None:
    dao = ExportChecklistDAO(project_db)
    dao.set_checked(ADDED, True)
    dao.set_checked(ADDED, False)

    result = dao.set_checked(ADDED, True)
    project_db.commit()

    assert result == [ADDED]
    assert _stored_keys(project_db) == [ADDED]


# ---------------------------------------------------------------------------
# -- clear_checked_items
# ---------------------------------------------------------------------------


def test_clearing_removes_every_key_and_returns_an_empty_list(project_db: Session) -> None:
    _seed(project_db, ADDED, MODIFICATION, REMOVED)

    result = ExportChecklistDAO(project_db).clear_checked_items()
    project_db.commit()

    assert result == []
    assert _stored_keys(project_db) == []


def test_clearing_an_empty_checklist_returns_an_empty_list(project_db: Session) -> None:
    result = ExportChecklistDAO(project_db).clear_checked_items()
    project_db.commit()

    assert result == []
    assert _stored_keys(project_db) == []


def test_a_key_cleared_in_this_session_can_be_ticked_again(project_db: Session) -> None:
    dao = ExportChecklistDAO(project_db)
    dao.set_checked(ADDED, True)
    dao.set_checked(REMOVED, True)
    dao.clear_checked_items()

    result = dao.set_checked(ADDED, True)
    project_db.commit()

    assert result == [ADDED]
    assert _stored_keys(project_db) == [ADDED]


# ---------------------------------------------------------------------------
# -- Transaction ownership
# ---------------------------------------------------------------------------


@mark.parametrize(
    "change",
    [
        param(lambda dao: dao.set_checked(MODIFICATION, True), id="tick"),
        param(lambda dao: dao.set_checked(ADDED, False), id="untick"),
        param(lambda dao: dao.clear_checked_items(), id="clear"),
    ],
)
def test_changes_are_discarded_when_the_caller_rolls_back(
    project_db: Session,
    change: Callable[[ExportChecklistDAO], object],
) -> None:
    _seed(project_db, ADDED, REMOVED)

    change(ExportChecklistDAO(project_db))
    project_db.rollback()

    assert _stored_keys(project_db) == [ADDED, REMOVED]
