"""Integration tests for ``/api/projects/<pk>/export/checklist`` (``ProjectExportChecklistView``).

``PATCH`` ticks or unticks one exporter work item and ``DELETE`` clears them all.
Both answer with the full, sorted list of ticked item keys, which the export
payload also carries as ``checked_item_keys``. The keys are built by the
frontend (``added:<session id>``, ``removed:<session id>``,
``modification:<session ids>``) and are opaque to the backend.
"""

import json

from django.http import HttpResponse
from django.test import Client
from pytest import mark, param
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.projects.models import Project
from src.projects.projects_db.models import ExportChecklistItem
from tests.integration._export_seed import seed_reference_data, uid
from tests.integration.conftest import ExportDBs

ADDED = f"added:{uid(103).hex}"
REMOVED = f"removed:{uid(102).hex}"
MODIFICATION = f"modification:{uid(100).hex},{uid(101).hex}"


def _url(project_id: int) -> str:
    return f"/api/projects/{project_id}/export/checklist"


def _patch(client: Client, project_id: int, body: object) -> HttpResponse:
    """PATCH the endpoint; a ``str`` body is sent as is, anything else as JSON."""
    data = body if isinstance(body, str) else json.dumps(body)
    return client.patch(_url(project_id), data=data, content_type="application/json")


def _tick(client: Client, project_id: int, item_key: str) -> HttpResponse:
    return _patch(client, project_id, {"item_key": item_key, "checked": True})


def _untick(client: Client, project_id: int, item_key: str) -> HttpResponse:
    return _patch(client, project_id, {"item_key": item_key, "checked": False})


def _stored_keys(db: Session) -> list[str]:
    """Every key in the project's checklist table, read straight from the database."""
    db.rollback()  # end any open read so the endpoint's commit is visible
    return sorted(db.scalars(select(ExportChecklistItem.item_key)))


# ---------------------------------------------------------------------------
# -- Auth / project guards
# ---------------------------------------------------------------------------


@mark.parametrize(
    ("method", "body"),
    [
        param("patch", {"item_key": MODIFICATION, "checked": True}, id="tick"),
        param("patch", {"item_key": ADDED, "checked": False}, id="untick"),
        param("delete", None, id="clear"),
    ],
)
def test_unauthenticated_request_returns_401_and_changes_nothing(
    auth_client: Client,
    project: Project,
    project_db: Session,
    method: str,
    body: dict | None,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = getattr(Client(), method)(
        _url(project.pk),
        data=json.dumps(body),
        content_type="application/json",
    )

    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"
    assert _stored_keys(project_db) == [ADDED]


@mark.parametrize("method", ["patch", "delete"])
def test_unknown_project_returns_404(auth_client: Client, project: Project, method: str) -> None:
    response = getattr(auth_client, method)(
        _url(project.pk + 1000),
        data=json.dumps({"item_key": ADDED, "checked": True}),
        content_type="application/json",
    )

    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


@mark.parametrize("method", ["patch", "delete"])
def test_unauthenticated_request_for_an_unknown_project_returns_401(
    project: Project,
    method: str,
) -> None:
    response = getattr(Client(), method)(_url(project.pk + 1000))

    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


@mark.parametrize("method", ["GET", "POST", "PUT"])
def test_unsupported_method_returns_405_and_changes_nothing(
    auth_client: Client,
    project: Project,
    project_db: Session,
    method: str,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = auth_client.generic(
        method,
        _url(project.pk),
        data=json.dumps({"item_key": REMOVED, "checked": True}),
        content_type="application/json",
    )

    assert response.status_code == 405
    assert _stored_keys(project_db) == [ADDED]


# ---------------------------------------------------------------------------
# -- PATCH: tick one item
# ---------------------------------------------------------------------------


def test_ticking_an_item_stores_it_and_returns_it(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    response = _tick(auth_client, project.pk, ADDED)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"timestamp", "message", "data"}
    assert body["message"] == "Export checklist updated successfully"
    assert body["data"] == {"checked_item_keys": [ADDED]}
    assert _stored_keys(project_db) == [ADDED]


def test_every_ticked_key_is_returned_in_sorted_order(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    first = _tick(auth_client, project.pk, REMOVED)
    second = _tick(auth_client, project.pk, ADDED)
    third = _tick(auth_client, project.pk, MODIFICATION)

    assert first.json()["data"] == {"checked_item_keys": [REMOVED]}
    assert second.json()["data"] == {"checked_item_keys": [ADDED, REMOVED]}
    assert third.json()["data"] == {"checked_item_keys": [ADDED, MODIFICATION, REMOVED]}


def test_ticking_the_same_item_twice_keeps_one_entry(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = _tick(auth_client, project.pk, ADDED)

    assert response.status_code == 200
    assert response.json()["data"] == {"checked_item_keys": [ADDED]}
    assert _stored_keys(project_db) == [ADDED]


def test_keys_differing_only_in_case_are_separate_items(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, "added:abc")

    response = _tick(auth_client, project.pk, "added:ABC")

    assert response.json()["data"] == {"checked_item_keys": ["added:ABC", "added:abc"]}


@mark.parametrize(
    "item_key",
    [
        param("", id="empty"),
        param(" ", id="blank"),
        param("modification:" + ",".join(uid(n).hex for n in range(300)), id="very-long"),
        param("alteração:sábado → 日本語 🙂", id="unicode"),
        param("a:b,c;d%20e%_f", id="separators-and-wildcards"),
        param('it\'s "quoted" \\ back`tick', id="quotes"),
        param("x'; DROP TABLE export_checklist_items; --", id="sql"),
        param("line one\nline two\ttabbed", id="whitespace-controls"),
    ],
)
def test_any_string_is_stored_verbatim_as_a_key(
    auth_client: Client,
    project: Project,
    project_db: Session,
    item_key: str,
) -> None:
    ticked = _tick(auth_client, project.pk, item_key)

    assert ticked.status_code == 200
    assert ticked.json()["data"] == {"checked_item_keys": [item_key]}
    assert _stored_keys(project_db) == [item_key]

    unticked = _untick(auth_client, project.pk, item_key)

    assert unticked.json()["data"] == {"checked_item_keys": []}
    assert _stored_keys(project_db) == []


def test_unknown_extra_fields_are_ignored(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    response = _patch(
        auth_client,
        project.pk,
        {"item_key": ADDED, "checked": True, "note": "done on Monday"},
    )

    assert response.status_code == 200
    assert response.json()["data"] == {"checked_item_keys": [ADDED]}


def test_ticks_are_shared_by_every_user_of_the_project(
    auth_client: Client,
    other_auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = _tick(other_auth_client, project.pk, REMOVED)

    assert response.status_code == 200
    assert response.json()["data"] == {"checked_item_keys": [ADDED, REMOVED]}


# ---------------------------------------------------------------------------
# -- PATCH: untick one item
# ---------------------------------------------------------------------------


def test_unticking_removes_only_that_item(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)
    _tick(auth_client, project.pk, MODIFICATION)
    _tick(auth_client, project.pk, REMOVED)

    response = _untick(auth_client, project.pk, MODIFICATION)

    assert response.status_code == 200
    assert response.json()["message"] == "Export checklist updated successfully"
    assert response.json()["data"] == {"checked_item_keys": [ADDED, REMOVED]}
    assert _stored_keys(project_db) == [ADDED, REMOVED]


def test_unticking_an_item_that_was_never_ticked_changes_nothing(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = _untick(auth_client, project.pk, REMOVED)

    assert response.status_code == 200
    assert response.json()["data"] == {"checked_item_keys": [ADDED]}
    assert _stored_keys(project_db) == [ADDED]


def test_unticking_on_an_empty_checklist_returns_an_empty_list(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    response = _untick(auth_client, project.pk, ADDED)

    assert response.status_code == 200
    assert response.json()["data"] == {"checked_item_keys": []}
    assert _stored_keys(project_db) == []


def test_an_unticked_item_can_be_ticked_again(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)
    _untick(auth_client, project.pk, ADDED)

    response = _tick(auth_client, project.pk, ADDED)

    assert response.json()["data"] == {"checked_item_keys": [ADDED]}
    assert _stored_keys(project_db) == [ADDED]


# ---------------------------------------------------------------------------
# -- PATCH: invalid bodies
# ---------------------------------------------------------------------------


@mark.parametrize(
    "body",
    [
        param("this is not json", id="not-json"),
        param("", id="empty-body"),
        param('{"item_key": "added:1", "checked": true', id="truncated-json"),
        param([], id="json-array"),
        param(None, id="json-null"),
        param(json.dumps(ADDED), id="json-string"),
    ],
)
def test_body_that_is_not_a_json_object_returns_400_and_changes_nothing(
    auth_client: Client,
    project: Project,
    project_db: Session,
    body: object,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = _patch(auth_client, project.pk, body)

    assert response.status_code == 400
    error = response.json()
    assert set(error) == {"error", "message"}
    assert error["error"] == "generic.invalid_body"
    assert _stored_keys(project_db) == [ADDED]


@mark.parametrize(
    ("body", "field"),
    [
        param({}, "item_key", id="no-fields"),
        param({"item_key": ADDED}, "checked", id="missing-checked"),
        param({"checked": False}, "item_key", id="missing-item-key"),
        param({"item_key": ADDED, "checked": "maybe"}, "checked", id="checked-is-a-word"),
        param({"item_key": ADDED, "checked": None}, "checked", id="checked-is-null"),
        param({"item_key": ADDED, "checked": [False]}, "checked", id="checked-is-a-list"),
        param({"item_key": 103, "checked": True}, "item_key", id="item-key-is-a-number"),
        param({"item_key": None, "checked": True}, "item_key", id="item-key-is-null"),
        param({"item_key": [REMOVED], "checked": True}, "item_key", id="item-key-is-a-list"),
        param({"item_key": {"id": 1}, "checked": True}, "item_key", id="item-key-is-an-object"),
    ],
)
def test_missing_or_mistyped_field_returns_400_naming_it_and_changes_nothing(
    auth_client: Client,
    project: Project,
    project_db: Session,
    body: dict,
    field: str,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = _patch(auth_client, project.pk, body)

    assert response.status_code == 400
    error = response.json()
    assert set(error) == {"error", "message"}
    assert error["error"] == "generic.invalid_body"
    assert error["message"].startswith(f"{field}: ")
    assert _stored_keys(project_db) == [ADDED]


# ---------------------------------------------------------------------------
# -- DELETE: clear everything
# ---------------------------------------------------------------------------


def test_clearing_unticks_every_item(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)
    _tick(auth_client, project.pk, MODIFICATION)

    response = auth_client.delete(_url(project.pk))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"timestamp", "message", "data"}
    assert body["message"] == "Export checklist cleared successfully"
    assert body["data"] == {"checked_item_keys": []}
    assert _stored_keys(project_db) == []


def test_clearing_an_empty_checklist_succeeds(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    response = auth_client.delete(_url(project.pk))

    assert response.status_code == 200
    assert response.json()["data"] == {"checked_item_keys": []}
    assert _stored_keys(project_db) == []


def test_items_ticked_after_clearing_are_the_only_ones_listed(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)
    _tick(auth_client, project.pk, MODIFICATION)
    auth_client.delete(_url(project.pk))

    response = _tick(auth_client, project.pk, REMOVED)

    assert response.json()["data"] == {"checked_item_keys": [REMOVED]}


# ---------------------------------------------------------------------------
# -- Project isolation
# ---------------------------------------------------------------------------


def test_ticks_are_invisible_to_another_project(
    auth_client: Client,
    project: Project,
    project_db: Session,
    second_project: Project,
    second_project_db: Session,
) -> None:
    _tick(auth_client, project.pk, ADDED)

    response = _tick(auth_client, second_project.pk, REMOVED)

    assert response.json()["data"] == {"checked_item_keys": [REMOVED]}
    assert _stored_keys(project_db) == [ADDED]
    assert _stored_keys(second_project_db) == [REMOVED]


@mark.parametrize("action", ["untick", "clear"])
def test_removing_ticks_in_one_project_leaves_the_other_untouched(
    auth_client: Client,
    project: Project,
    project_db: Session,
    second_project: Project,
    second_project_db: Session,
    action: str,
) -> None:
    _tick(auth_client, project.pk, ADDED)
    _tick(auth_client, second_project.pk, ADDED)

    if action == "untick":
        response = _untick(auth_client, second_project.pk, ADDED)
    else:
        response = auth_client.delete(_url(second_project.pk))

    assert response.json()["data"] == {"checked_item_keys": []}
    assert _stored_keys(second_project_db) == []
    assert _stored_keys(project_db) == [ADDED]


# ---------------------------------------------------------------------------
# -- The export payload carries the checked keys
# ---------------------------------------------------------------------------


def test_export_payload_lists_checked_items(auth_client: Client, export_dbs: ExportDBs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
    project_id = export_dbs.project_id
    _tick(auth_client, project_id, REMOVED)
    _tick(auth_client, project_id, ADDED)

    response = auth_client.get(f"/api/projects/{project_id}/export/")

    assert response.status_code == 200
    assert response.json()["data"]["checked_item_keys"] == [ADDED, REMOVED]
