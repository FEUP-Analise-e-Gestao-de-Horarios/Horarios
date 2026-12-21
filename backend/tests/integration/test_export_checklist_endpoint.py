"""Integration tests for ``/api/projects/<pk>/export/checklist`` (``ProjectExportChecklistView``).

``PATCH`` ticks or unticks one exporter work item and ``DELETE`` clears them all.
Both answer with the full list of ticked item keys, which the export payload
also carries as ``checked_item_keys``.
"""

import json

from django.test import Client
from pytest import mark

from tests.integration._export_seed import seed_reference_data


def _url(project_id: int) -> str:
    return f"/api/projects/{project_id}/export/checklist"


def _patch(client: Client, project_id: int, body: dict | str):
    data = body if isinstance(body, str) else json.dumps(body)
    return client.patch(_url(project_id), data=data, content_type="application/json")


# ---------------------------------------------------------------------------
# -- Auth / project guards
# ---------------------------------------------------------------------------


@mark.parametrize("method", ["patch", "delete"])
def test_unauthenticated_returns_401(project, method: str) -> None:
    response = getattr(Client(), method)(_url(project.pk))
    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


@mark.parametrize("method", ["patch", "delete"])
def test_unknown_project_returns_404(auth_client: Client, project, method: str) -> None:
    response = getattr(auth_client, method)(_url(project.pk + 1000))
    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


# ---------------------------------------------------------------------------
# -- PATCH: tick / untick one item
# ---------------------------------------------------------------------------


def test_checking_items_returns_every_checked_key(auth_client: Client, project, project_db) -> None:
    first = _patch(auth_client, project.pk, {"item_key": "modification:abc", "checked": True})
    second = _patch(auth_client, project.pk, {"item_key": "conflict:x", "checked": True})

    assert first.status_code == 200
    assert first.json()["message"] == "Export checklist updated successfully"
    assert first.json()["data"] == {"checked_item_keys": ["modification:abc"]}
    assert second.json()["data"] == {"checked_item_keys": ["conflict:x", "modification:abc"]}


def test_checking_the_same_item_twice_keeps_one_entry(
    auth_client: Client,
    project,
    project_db,
) -> None:
    _patch(auth_client, project.pk, {"item_key": "modification:abc", "checked": True})
    response = _patch(auth_client, project.pk, {"item_key": "modification:abc", "checked": True})

    assert response.json()["data"] == {"checked_item_keys": ["modification:abc"]}


def test_unchecking_removes_only_that_item(auth_client: Client, project, project_db) -> None:
    _patch(auth_client, project.pk, {"item_key": "modification:abc", "checked": True})
    _patch(auth_client, project.pk, {"item_key": "conflict:x", "checked": True})

    response = _patch(auth_client, project.pk, {"item_key": "modification:abc", "checked": False})

    assert response.status_code == 200
    assert response.json()["data"] == {"checked_item_keys": ["conflict:x"]}


@mark.parametrize(
    "body",
    [
        "this is not json",
        {},
        {"item_key": "modification:abc"},
        {"checked": True},
        {"item_key": "modification:abc", "checked": "maybe"},
    ],
)
def test_invalid_body_returns_400(
    auth_client: Client,
    project,
    project_db,
    body: dict | str,
) -> None:
    response = _patch(auth_client, project.pk, body)

    assert response.status_code == 400
    assert response.json()["error"] == "generic.invalid_body"


# ---------------------------------------------------------------------------
# -- DELETE: clear everything
# ---------------------------------------------------------------------------


def test_delete_clears_every_checked_item(auth_client: Client, project, project_db) -> None:
    _patch(auth_client, project.pk, {"item_key": "modification:abc", "checked": True})
    _patch(auth_client, project.pk, {"item_key": "conflict:x", "checked": True})

    response = auth_client.delete(_url(project.pk))

    assert response.status_code == 200
    assert response.json()["message"] == "Export checklist cleared successfully"
    assert response.json()["data"] == {"checked_item_keys": []}


# ---------------------------------------------------------------------------
# -- The export payload carries the checked keys
# ---------------------------------------------------------------------------


def test_export_payload_lists_checked_items(auth_client: Client, export_dbs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
    project_id = export_dbs.project_id
    _patch(auth_client, project_id, {"item_key": "conflict:x", "checked": True})

    response = auth_client.post(
        f"/api/projects/{project_id}/export/",
        data=json.dumps({}),
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["data"]["checked_item_keys"] == ["conflict:x"]
