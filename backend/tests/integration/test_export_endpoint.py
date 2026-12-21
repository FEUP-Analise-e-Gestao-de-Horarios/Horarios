"""Integration tests for ``POST /api/projects/<pk>/export/`` (``ProjectExportView``).

Drives the whole exporter pipeline through the Django test client against two
seeded per-project SQLite files: auth/project guards, the diff → conflicts →
modification-steps computation and the shape of the response.
"""

import json
from unittest.mock import patch

from django.test import Client
from pytest import mark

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


def _export_url(project_id: int) -> str:
    return f"/api/projects/{project_id}/export/"


def _post(client: Client, project_id: int):
    return client.post(_export_url(project_id))


def _seed_move(export_dbs):
    """Seed one session moved from 08:30 to 10:00; return its UUID."""
    session_id = uid(100)
    block = uid(200)
    seed_reference_data(export_dbs.initial)
    seed_session(export_dbs.initial, session_id=session_id, start_time=830, original_block_id=block)
    seed_reference_data(export_dbs.general)
    seed_session(
        export_dbs.general,
        session_id=session_id,
        start_time=1000,
        original_block_id=block,
    )
    return session_id


# ---------------------------------------------------------------------------
# -- Auth / project / method guards
# ---------------------------------------------------------------------------


def test_unauthenticated_returns_401(project) -> None:
    response = _post(Client(), project.pk)
    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


def test_unknown_project_returns_404(auth_client: Client, project) -> None:
    response = _post(auth_client, project.pk + 1000)
    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


@mark.parametrize("method", ["get", "put", "patch", "delete"])
def test_non_post_methods_return_405(auth_client: Client, project, method: str) -> None:
    response = getattr(auth_client, method)(_export_url(project.pk))
    assert response.status_code == 405


# ---------------------------------------------------------------------------
# -- No changes
# ---------------------------------------------------------------------------


def test_identical_databases_return_empty_payload(auth_client: Client, export_dbs) -> None:
    session_id = uid(100)
    block = uid(200)
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        seed_session(db, session_id=session_id, start_time=830, original_block_id=block)

    response = _post(auth_client, export_dbs.project_id)

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "Project export computed successfully"
    assert body["data"] == {
        "added_removed_sessions": {"added": [], "removed": []},
        "rooms_conflicts": [],
        "teacher_conflicts": [],
        "classes_conflicts": [],
        "modification_steps": [],
        "checked_item_keys": [],
    }


# ---------------------------------------------------------------------------
# -- Move
# ---------------------------------------------------------------------------


def test_move_payload(auth_client: Client, export_dbs) -> None:
    session_id = _seed_move(export_dbs)

    response = _post(auth_client, export_dbs.project_id)

    assert response.status_code == 200
    data = response.json()["data"]
    assert len(data["modification_steps"]) == 1
    step = data["modification_steps"][0]
    assert step["type"] == "move"
    assert step["session_ids"] == [session_id.hex]
    # Only the fields that changed are listed.
    assert step["modifications"] == {"start_time": {"old": 830, "new": 1000}}
    assert step["session"]["id"] == str(session_id)
    assert step["session"]["rooms"] == ["B101"]
    assert step["session"]["classes"] == ["1LEIC01"]


def test_request_body_is_ignored(auth_client: Client, export_dbs) -> None:
    _seed_move(export_dbs)

    # The endpoint takes no input, so whatever is sent makes no difference.
    response = auth_client.post(
        _export_url(export_dbs.project_id),
        data="this is not json",
        content_type="application/json",
    )

    assert response.status_code == 200
    assert len(response.json()["data"]["modification_steps"]) == 1


# ---------------------------------------------------------------------------
# -- Exchange
# ---------------------------------------------------------------------------


def test_exact_swap_reported_as_exchange(auth_client: Client, export_dbs) -> None:
    session_a = uid(101)
    session_b = uid(102)
    block_a = uid(201)
    block_b = uid(202)
    for db, (a_start, b_start) in (
        (export_dbs.initial, (830, 1000)),
        (export_dbs.general, (1000, 830)),
    ):
        seed_reference_data(db)
        seed_session(
            db,
            session_id=session_a,
            start_time=a_start,
            original_block_id=block_a,
            rooms=(ROOM_A,),
        )
        seed_session(
            db,
            session_id=session_b,
            start_time=b_start,
            original_block_id=block_b,
            rooms=(ROOM_A,),
            class_subjects=((CLASS_B, SUBJECT_A),),
        )

    response = _post(auth_client, export_dbs.project_id)

    assert response.status_code == 200
    steps = response.json()["data"]["modification_steps"]
    assert len(steps) == 2
    assert {step["type"] for step in steps} == {"exchange"}


# ---------------------------------------------------------------------------
# -- Added / removed sessions
# ---------------------------------------------------------------------------


def test_added_and_removed_sessions_are_reported(auth_client: Client, export_dbs) -> None:
    added_id = uid(110)
    removed_id = uid(111)
    seed_reference_data(export_dbs.initial)
    # Only in the initial DB -> removed.
    seed_session(
        export_dbs.initial,
        session_id=removed_id,
        start_time=830,
        original_block_id=uid(210),
    )
    seed_reference_data(export_dbs.general)
    # Only in the general DB -> added.
    seed_session(
        export_dbs.general,
        session_id=added_id,
        start_time=1000,
        original_block_id=uid(211),
    )

    response = _post(auth_client, export_dbs.project_id)

    assert response.status_code == 200
    data = response.json()["data"]
    added_removed = data["added_removed_sessions"]
    assert {record["id"] for record in added_removed["added"]} == {added_id.hex}
    assert {record["id"] for record in added_removed["removed"]} == {removed_id.hex}
    # Neither an added nor a removed session is a modification.
    assert data["modification_steps"] == []


# ---------------------------------------------------------------------------
# -- Conflicts
# ---------------------------------------------------------------------------


def test_room_conflict_is_reported(auth_client: Client, export_dbs) -> None:
    session_1 = uid(120)
    session_2 = uid(121)
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        # Two overlapping sessions sharing room A but with disjoint teachers and
        # classes, so only a room conflict is produced.
        seed_session(
            db,
            session_id=session_1,
            start_time=830,
            original_block_id=uid(220),
            rooms=(ROOM_A,),
            teachers=(TEACHER_A,),
            class_subjects=((CLASS_A, SUBJECT_A),),
        )
        seed_session(
            db,
            session_id=session_2,
            start_time=845,
            original_block_id=uid(221),
            rooms=(ROOM_A,),
            teachers=(TEACHER_B,),
            class_subjects=((CLASS_B, SUBJECT_A),),
        )

    response = _post(auth_client, export_dbs.project_id)

    assert response.status_code == 200
    data = response.json()["data"]
    assert len(data["rooms_conflicts"]) == 1
    conflict = data["rooms_conflicts"][0]
    assert conflict["room_name"] == "B101"
    assert conflict["collisions"] == 2
    # Conflict session ids come from hydrated UUID columns -> hyphenated form.
    assert {str(session_1), str(session_2)} == set(conflict["session_ids"])
    assert data["teacher_conflicts"] == []
    assert data["classes_conflicts"] == []


# ---------------------------------------------------------------------------
# -- Recomputation
# ---------------------------------------------------------------------------


def test_repeated_calls_recompute_the_same_payload(auth_client: Client, export_dbs) -> None:
    _seed_move(export_dbs)

    first = _post(auth_client, export_dbs.project_id)
    second = _post(auth_client, export_dbs.project_id)

    # Nothing is cached: every call computes, and unchanged data gives equal output.
    assert first.json()["message"] == "Project export computed successfully"
    assert second.json()["message"] == "Project export computed successfully"
    assert second.json()["data"] == first.json()["data"]


def test_export_reflects_a_session_edit_made_through_the_api(
    auth_client: Client,
    export_dbs,
) -> None:
    _seed_move(export_dbs)
    # A second session, identical in both databases, so it starts with no step.
    other_session = uid(101)
    for db in (export_dbs.initial, export_dbs.general):
        seed_session(
            db,
            session_id=other_session,
            start_time=1400,
            original_block_id=uid(201),
            rooms=(ROOM_B,),
            teachers=(TEACHER_B,),
            class_subjects=((CLASS_B, SUBJECT_A),),
        )

    first = _post(auth_client, export_dbs.project_id)
    assert len(first.json()["data"]["modification_steps"]) == 1

    patched = auth_client.patch(
        f"/api/projects/{export_dbs.project_id}/sessions/{other_session}",
        data=json.dumps({"start_time": 1600}),
        content_type="application/json",
    )
    assert patched.status_code == 200

    response = _post(auth_client, export_dbs.project_id)

    assert response.status_code == 200
    assert len(response.json()["data"]["modification_steps"]) == 2


def test_failed_exports_do_not_break_later_ones(auth_client: Client, export_dbs) -> None:
    _seed_move(export_dbs)
    auth_client.raise_request_exception = False

    # Fail while the baseline database is attached, more times than SQLite allows
    # attached databases. A leaked attachment per failure would exhaust the limit.
    with patch(
        "src.projects.views.export.SessionDAO.get_changes_only",
        side_effect=RuntimeError("boom"),
    ):
        statuses = [_post(auth_client, export_dbs.project_id).status_code for _ in range(12)]
    assert statuses == [500] * 12

    response = _post(auth_client, export_dbs.project_id)

    assert response.status_code == 200
    assert len(response.json()["data"]["modification_steps"]) == 1


# ---------------------------------------------------------------------------
# -- Response envelope
# ---------------------------------------------------------------------------


def test_response_envelope_has_message_and_data(auth_client: Client, export_dbs) -> None:
    _seed_move(export_dbs)

    body = _post(auth_client, export_dbs.project_id).json()

    assert set(body) >= {"message", "data", "timestamp"}
