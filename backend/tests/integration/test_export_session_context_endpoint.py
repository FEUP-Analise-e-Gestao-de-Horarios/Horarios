"""Integration tests for ``GET /api/projects/<pk>/export/session-context``.

``ProjectExportSessionContextView`` returns the timetables of the classes,
rooms and teachers an added or removed session involves. An added session is
read from the current (general) database; a removed one only exists in the
baseline (initial) database, so ``change`` picks which of the two is read.
"""

import uuid

from django.test import Client
from pytest import mark

from src.projects.projects_db.models import Room, Teacher
from tests.factories import make_room_red_block, make_teacher_red_block
from tests.integration._export_seed import (
    CLASS_A,
    CLASS_B,
    ROOM_A,
    ROOM_B,
    SUBJECT_A,
    TEACHER_A,
    TEACHER_B,
    seed_reference_data,
    seed_session,
    uid,
)

ADDED_SESSION = uid(103)
REMOVED_SESSION = uid(102)


def _get(client: Client, project_id: int, **params: object):
    """GET the endpoint; list values are sent as repeated query keys."""
    return client.get(f"/api/projects/{project_id}/export/session-context", params)


def _seed(export_dbs) -> None:
    """Seed a baseline plus one session only in each database.

    ``REMOVED_SESSION`` (class A, room A, teacher A) exists only in the initial
    database and ``ADDED_SESSION`` (class B, room B, teacher B) only in the
    general one.
    """
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        seed_session(db, session_id=uid(100), start_time=830, original_block_id=uid(200))
    seed_session(
        export_dbs.initial,
        session_id=REMOVED_SESSION,
        start_time=1600,
        original_block_id=uid(202),
    )
    seed_session(
        export_dbs.general,
        session_id=ADDED_SESSION,
        start_time=1700,
        original_block_id=uid(203),
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_A),),
    )


def _session_ids(resource: dict) -> set[str]:
    return {session["id"] for block in resource["blocks"] for session in block["sessions"]}


# ---------------------------------------------------------------------------
# -- Auth / project guards
# ---------------------------------------------------------------------------


def test_unauthenticated_returns_401(project) -> None:
    response = _get(Client(), project.pk, change="added")
    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


def test_unknown_project_returns_404(auth_client: Client, project) -> None:
    response = _get(auth_client, project.pk + 1000, change="added")
    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


# ---------------------------------------------------------------------------
# -- Query validation
# ---------------------------------------------------------------------------


@mark.parametrize(
    "params",
    [
        {},
        {"change": "moved"},
        {"change": "added", "class_ids": ["not-a-uuid"]},
        {"change": "added", "room_ids": ["not-a-uuid"]},
        {"change": "added", "teacher_ids": ["not-a-uuid"]},
    ],
)
def test_invalid_query_returns_400(auth_client: Client, export_dbs, params: dict) -> None:
    response = _get(auth_client, export_dbs.project_id, **params)

    assert response.status_code == 400
    assert response.json()["error"] == "generic.invalid_body"


# ---------------------------------------------------------------------------
# -- Added session: read from the general database
# ---------------------------------------------------------------------------


def test_added_session_context_comes_from_the_general_database(
    auth_client: Client,
    export_dbs,
) -> None:
    _seed(export_dbs)

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[CLASS_B],
        room_ids=[ROOM_B],
        teacher_ids=[TEACHER_B],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "Export session context retrieved successfully"
    data = body["data"]
    (class_resource,) = data["classes"]
    (room_resource,) = data["rooms"]
    (teacher_resource,) = data["teachers"]

    assert class_resource["id"] == str(CLASS_B)
    assert class_resource["kind"] == "class"
    assert class_resource["title"] == "1LEIC02"
    assert class_resource["subtitle"].endswith("· 1º ano")
    assert room_resource["kind"] == "room"
    assert room_resource["title"] == "B102"
    assert teacher_resource["kind"] == "teacher"
    assert teacher_resource["title"] == "BB"
    assert teacher_resource["subtitle"] == "Bruno Beta"

    for resource in (class_resource, room_resource, teacher_resource):
        assert _session_ids(resource) == {str(ADDED_SESSION)}


# ---------------------------------------------------------------------------
# -- Removed session: read from the initial database
# ---------------------------------------------------------------------------


def test_removed_session_context_comes_from_the_initial_database(
    auth_client: Client,
    export_dbs,
) -> None:
    _seed(export_dbs)
    ids = {"class_ids": [CLASS_A], "room_ids": [ROOM_A], "teacher_ids": [TEACHER_A]}

    removed = _get(auth_client, export_dbs.project_id, change="removed", **ids)
    current = _get(auth_client, export_dbs.project_id, change="added", **ids)

    assert removed.status_code == 200
    for kind in ("classes", "rooms", "teachers"):
        (baseline_resource,) = removed.json()["data"][kind]
        (current_resource,) = current.json()["data"][kind]
        # The removed session is only visible when reading the baseline.
        assert str(REMOVED_SESSION) in _session_ids(baseline_resource)
        assert str(REMOVED_SESSION) not in _session_ids(current_resource)


# ---------------------------------------------------------------------------
# -- Ids
# ---------------------------------------------------------------------------


def test_several_ids_per_kind_are_returned_in_request_order(
    auth_client: Client,
    export_dbs,
) -> None:
    _seed(export_dbs)

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[CLASS_B, CLASS_A],
        room_ids=[ROOM_B, ROOM_A],
        teacher_ids=[TEACHER_B, TEACHER_A],
    )

    data = response.json()["data"]
    assert [resource["title"] for resource in data["classes"]] == ["1LEIC02", "1LEIC01"]
    assert [resource["title"] for resource in data["rooms"]] == ["B102", "B101"]
    assert [resource["title"] for resource in data["teachers"]] == ["BB", "AA"]


def test_ids_without_hyphens_are_accepted(auth_client: Client, export_dbs) -> None:
    _seed(export_dbs)

    # The export payload carries ids in this compact form.
    response = _get(auth_client, export_dbs.project_id, change="added", room_ids=[ROOM_B.hex])

    assert response.status_code == 200
    assert [resource["id"] for resource in response.json()["data"]["rooms"]] == [str(ROOM_B)]


def test_unknown_ids_are_skipped(auth_client: Client, export_dbs) -> None:
    _seed(export_dbs)
    unknown = uuid.UUID(int=999)

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[unknown],
        room_ids=[unknown],
        teacher_ids=[unknown],
    )

    assert response.status_code == 200
    assert response.json()["data"] == {"classes": [], "rooms": [], "teachers": []}


def test_no_ids_returns_empty_lists(auth_client: Client, export_dbs) -> None:
    _seed(export_dbs)

    response = _get(auth_client, export_dbs.project_id, change="added")

    assert response.status_code == 200
    assert response.json()["data"] == {"classes": [], "rooms": [], "teachers": []}


# ---------------------------------------------------------------------------
# -- Red blocks
# ---------------------------------------------------------------------------


def test_red_blocks_are_included(auth_client: Client, export_dbs) -> None:
    _seed(export_dbs)
    general = export_dbs.general
    make_room_red_block(general, room=general.get(Room, ROOM_B), id=uid(600))
    make_teacher_red_block(general, teacher=general.get(Teacher, TEACHER_B), id=uid(601))

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[CLASS_B],
        room_ids=[ROOM_B],
        teacher_ids=[TEACHER_B],
    )

    data = response.json()["data"]
    assert [block["id"] for block in data["rooms"][0]["red_blocks"]] == [str(uid(600))]
    assert [block["id"] for block in data["teachers"][0]["red_blocks"]] == [str(uid(601))]
    assert data["classes"][0]["red_blocks"] == []
