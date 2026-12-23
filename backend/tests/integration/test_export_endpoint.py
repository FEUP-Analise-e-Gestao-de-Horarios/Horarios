"""Integration tests for ``GET /api/projects/<id>/export/`` (``ProjectExportView``).

Drives the whole exporter through the Django test client against two seeded
per-project SQLite files and pins the JSON the frontend reads as
``ProjectExportPayload``: added and removed sessions, conflicts, ordered
modification steps and checked item keys.

Ids keep the form each part of the pipeline gives them: 32-character hex in
what comes from the raw diff (added and removed sessions, ``session_ids``,
``dependencies``, relation rows), hyphenated in what comes from loaded rows
(conflicts, ``original_block_id`` and the ``session`` of a step). The frontend
normalises both.
"""

import json
import uuid
from collections.abc import Iterator

import pytest
from django.test import Client

from src.projects.models import Project
from src.projects.projects_db.models import ExportChecklistItem
from src.projects.projects_db.paths import general_db, initial_db, project_dir
from src.projects.projects_db.registry import evict_engine, get_session, init_engine
from src.projects.projects_db.schemas.weekday import WeekDay
from tests.integration._export_seed import (
    CLASS_A,
    CLASS_B,
    ROOM_A,
    ROOM_A_ROW,
    ROOM_B,
    ROOM_B_ROW,
    SUBJECT_A,
    SUBJECT_A_SNAPSHOT,
    SUBJECT_B,
    TEACHER_A,
    TEACHER_A_ROW,
    TEACHER_A_SNAPSHOT,
    TEACHER_B,
    WEEK,
    WEEK_2,
    seed_in_both,
    seed_reference_data,
    uid,
)
from tests.integration.conftest import ExportDBs

IN_CLASS_B = {"class_subjects": ((CLASS_B, SUBJECT_A),)}
ONE_WEEK = {"start": "2026-01-05", "end": "2026-01-05", "contiguous": True}


@pytest.fixture
def other_dbs(second_project: Project, dbs: ExportDBs) -> Iterator[ExportDBs]:
    """The databases of a second project, next to those of ``dbs`` and seeded like them."""
    general_path = general_db(second_project.pk)
    initial_path = initial_db(second_project.pk)
    project_dir(second_project.pk).mkdir(parents=True, exist_ok=True)
    init_engine(general_path)
    init_engine(initial_path)

    general = get_session(general_path)
    initial = get_session(initial_path)
    try:
        seed_reference_data(general)
        seed_reference_data(initial)
        yield ExportDBs(
            project=second_project,
            project_id=second_project.pk,
            general=general,
            initial=initial,
        )
    finally:
        general.close()
        initial.close()
        evict_engine(general_path)
        evict_engine(initial_path)


def _url(project_id: int) -> str:
    return f"/api/projects/{project_id}/export/"


def _export(client: Client, dbs: ExportDBs) -> dict:
    """Request the export of the project and return the ``data`` of a successful response."""
    response = client.get(_url(dbs.project_id))
    assert response.status_code == 200
    return response.json()["data"]


def _patch_session(client: Client, dbs: ExportDBs, session_id: uuid.UUID, body: dict) -> int:
    response = client.patch(
        f"/api/projects/{dbs.project_id}/sessions/{session_id}",
        data=json.dumps(body),
        content_type="application/json",
    )
    return response.status_code


def _empty_export() -> dict:
    """The payload of a project whose databases do not differ and hold no conflict."""
    return {
        "added_removed_sessions": {"added": [], "removed": []},
        "rooms_conflicts": [],
        "teacher_conflicts": [],
        "classes_conflicts": [],
        "modification_steps": [],
        "checked_item_keys": [],
    }


def _snapshot(number: int, **fields: object) -> dict:
    """The ``session`` of a step for session ``number`` as ``_seed`` makes it by default."""
    return {
        "id": str(uid(100 + number)),
        "original_block_id": str(uid(200 + number)),
        "start_time": 830,
        "duration": 2,
        "weekday": "monday",
        "week": "2026-01-05",
        "rooms": ["B101"],
        "room_details": [ROOM_A_ROW],
        "teachers": [TEACHER_A_SNAPSHOT],
        "classes": ["1LEIC01"],
        "subjects": [SUBJECT_A_SNAPSHOT],
        **fields,
    }


def _step(number: int, **fields: object) -> dict:
    """A step for session ``number`` alone, in a block that only runs in the first week."""
    return {
        "type": "move",
        "original_block_id": str(uid(200 + number)),
        "session_ids": [uid(100 + number).hex],
        "weeks": ["2026-01-05"],
        "week_range": ONE_WEEK,
        "applies_to_all_weeks": True,
        "dependencies": [],
        "dependency_conflicts": {},
        "session": _snapshot(number),
        **fields,
    }


def _record(number: int) -> dict:
    """The added or removed record of session ``number`` as ``_seed`` makes it by default."""
    return {
        "id": uid(100 + number).hex,
        "original_block_id": uid(200 + number).hex,
        "start_time": 830,
        "duration": 2,
        "weekday": "monday",
        "week": "2026-01-05",
        "type": "T",
        "room_ids": [ROOM_A.hex],
        "rooms": ["B101"],
        "room_details": [ROOM_A_ROW],
        "teacher_ids": [TEACHER_A.hex],
        "teachers": [TEACHER_A_SNAPSHOT],
        "teacher_details": [TEACHER_A_ROW],
        "class_ids": [CLASS_A.hex],
        "classes": ["1LEIC01"],
        "subject_ids": [SUBJECT_A.hex],
        "subjects": [SUBJECT_A_SNAPSHOT],
    }


# ---------------------------------------------------------------------------
# -- Auth / project / method guards
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("offset", [0, 1000], ids=["existing project", "unknown project"])
def test_unauthenticated_returns_401(dbs: ExportDBs, offset: int) -> None:
    seed_in_both(dbs, 1, initial={}, general={"start_time": 1000})

    response = Client().get(_url(dbs.project_id + offset))

    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


def test_unknown_project_returns_404(auth_client: Client, dbs: ExportDBs) -> None:
    response = auth_client.get(_url(dbs.project_id + 1000))

    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_methods_other_than_get_return_405(
    auth_client: Client,
    dbs: ExportDBs,
    method: str,
) -> None:
    response = getattr(auth_client, method)(_url(dbs.project_id))

    assert response.status_code == 405


# ---------------------------------------------------------------------------
# -- No changes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sessions", [0, 2], ids=["no sessions", "same sessions"])
def test_databases_that_do_not_differ_give_an_empty_export(
    auth_client: Client,
    dbs: ExportDBs,
    sessions: int,
) -> None:
    for number in range(sessions):
        seed_in_both(dbs, number, initial={}, general={}, start_time=830 + 200 * number)

    assert _export(auth_client, dbs) == _empty_export()


def test_response_is_a_success_envelope_around_the_export(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    body = auth_client.get(_url(dbs.project_id)).json()

    assert set(body) == {"timestamp", "message", "data"}
    assert body["message"] == "Project export computed successfully"


# ---------------------------------------------------------------------------
# -- Modification steps
# ---------------------------------------------------------------------------


def test_session_moved_to_another_time_and_room(auth_client: Client, dbs: ExportDBs) -> None:
    session_id = seed_in_both(
        dbs,
        1,
        initial={},
        general={"start_time": 1000, "rooms": (ROOM_B,)},
    )

    data = _export(auth_client, dbs)

    assert data == {
        "added_removed_sessions": {"added": [], "removed": []},
        "rooms_conflicts": [],
        "teacher_conflicts": [],
        "classes_conflicts": [],
        "modification_steps": [
            {
                "type": "move",
                "original_block_id": str(uid(201)),
                "session_ids": [session_id.hex],
                "weeks": ["2026-01-05"],
                "week_range": {"start": "2026-01-05", "end": "2026-01-05", "contiguous": True},
                "applies_to_all_weeks": True,
                # Only the fields that changed are listed.
                "modifications": {
                    "start_time": {"old": 830, "new": 1000},
                    "rooms": {"added": [ROOM_B_ROW], "removed": [ROOM_A_ROW]},
                },
                "dependencies": [],
                "dependency_conflicts": {},
                # The session as it was before the change.
                "session": {
                    "id": str(session_id),
                    "original_block_id": str(uid(201)),
                    "start_time": 830,
                    "duration": 2,
                    "weekday": "monday",
                    "week": "2026-01-05",
                    "rooms": ["B101"],
                    "room_details": [ROOM_A_ROW],
                    "teachers": [{"number": 1, "name": "Ada Alpha", "acronym": "AA"}],
                    "classes": ["1LEIC01"],
                    "subjects": [
                        {"name": "Inteligencia Artificial", "acronym": "IA", "code": "IA001"},
                    ],
                },
            },
        ],
        "checked_item_keys": [],
    }


@pytest.mark.xfail(
    strict=True,
    reason="weekday changes carry the stored enum names (MONDAY), not the payload's weekday values",
)
def test_weekday_change_uses_the_weekday_values_of_the_rest_of_the_payload(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    seed_in_both(dbs, 1, initial={}, general={"weekday": WeekDay.TUESDAY})

    (step,) = _export(auth_client, dbs)["modification_steps"]

    assert step["modifications"] == {"weekday": {"old": "monday", "new": "tuesday"}}
    assert step["session"]["weekday"] == "monday"


def test_sessions_swapping_times_are_two_exchange_steps(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    # Both sessions use room A and teacher A, but belong to different classes.
    first = seed_in_both(dbs, 1, initial={"start_time": 830}, general={"start_time": 1000})
    second = seed_in_both(
        dbs,
        2,
        initial={"start_time": 1000},
        general={"start_time": 830},
        **IN_CLASS_B,
    )

    data = _export(auth_client, dbs)

    assert data == {
        **_empty_export(),
        "modification_steps": [
            _step(
                1,
                type="exchange",
                modifications={"start_time": {"old": 830, "new": 1000}},
                dependencies=[second.hex],
                dependency_conflicts={second.hex: ["room", "teacher"]},
            ),
            _step(
                2,
                type="exchange",
                modifications={"start_time": {"old": 1000, "new": 830}},
                dependencies=[first.hex],
                dependency_conflicts={first.hex: ["room", "teacher"]},
                session=_snapshot(2, start_time=1000, classes=["1LEIC02"]),
            ),
        ],
    }


def test_session_moving_into_a_slot_another_one_left_comes_after_it(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    # The session that has to go first is the one that would otherwise come
    # second (higher id, later class). They share room A and teacher A.
    seed_in_both(dbs, 1, initial={"start_time": 1000}, general={"start_time": 830})
    leaver = seed_in_both(
        dbs,
        2,
        initial={"start_time": 830},
        general={"start_time": 1400},
        **IN_CLASS_B,
    )

    data = _export(auth_client, dbs)

    assert data == {
        **_empty_export(),
        "modification_steps": [
            _step(
                2,
                modifications={"start_time": {"old": 830, "new": 1400}},
                session=_snapshot(2, classes=["1LEIC02"]),
            ),
            _step(
                1,
                modifications={"start_time": {"old": 1000, "new": 830}},
                dependencies=[leaver.hex],
                dependency_conflicts={leaver.hex: ["room", "teacher"]},
                session=_snapshot(1, start_time=1000),
            ),
        ],
    }


def test_recurring_block_moved_in_every_week_is_one_step(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    first, second = (
        seed_in_both(
            dbs,
            number,
            initial={},
            general={"start_time": 1000},
            original_block_id=uid(300),
            week=week,
        )
        for number, week in ((1, WEEK), (2, WEEK_2))
    )

    data = _export(auth_client, dbs)

    assert data == {
        **_empty_export(),
        "modification_steps": [
            {
                "type": "move",
                "original_block_id": str(uid(300)),
                "session_ids": [first.hex, second.hex],
                "weeks": ["2026-01-05", "2026-01-12"],
                "week_range": {"start": "2026-01-05", "end": "2026-01-12", "contiguous": True},
                "applies_to_all_weeks": True,
                "modifications": {"start_time": {"old": 830, "new": 1000}},
                "dependencies": [],
                "dependency_conflicts": {},
                # The first week stands for the whole block.
                "session": _snapshot(1, original_block_id=str(uid(300))),
            },
        ],
    }


# ---------------------------------------------------------------------------
# -- Added / removed sessions
# ---------------------------------------------------------------------------


def test_sessions_in_only_one_database_are_added_or_removed(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    added = seed_in_both(
        dbs,
        1,
        initial=None,
        general={},
        start_time=1000,
        duration=3,
        weekday=WeekDay.TUESDAY,
        week=WEEK_2,
        type_="TP",
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_B),),
    )
    seed_in_both(dbs, 2, initial={}, general=None)

    data = _export(auth_client, dbs)

    assert data == {
        **_empty_export(),
        "added_removed_sessions": {
            "added": [
                {
                    "id": added.hex,
                    "original_block_id": uid(201).hex,
                    "start_time": 1000,
                    "duration": 3,
                    "weekday": "tuesday",
                    "week": "2026-01-12",
                    "type": "TP",
                    "room_ids": [ROOM_B.hex],
                    "rooms": ["B102"],
                    "room_details": [ROOM_B_ROW],
                    "teacher_ids": [TEACHER_B.hex],
                    "teachers": [{"number": 2, "name": "Bruno Beta", "acronym": "BB"}],
                    "teacher_details": [
                        {
                            "teacher_id": TEACHER_B.hex,
                            "teacher_number": 2,
                            "teacher_acronym": "BB",
                            "teacher_name": "Bruno Beta",
                        },
                    ],
                    "class_ids": [CLASS_B.hex],
                    "classes": ["1LEIC02"],
                    "subject_ids": [SUBJECT_B.hex],
                    "subjects": [
                        {"name": "Engenharia de Software", "acronym": "ES", "code": "ES001"},
                    ],
                },
            ],
            "removed": [_record(2)],
        },
    }


# ---------------------------------------------------------------------------
# -- Conflicts
# ---------------------------------------------------------------------------

CONFLICT_KINDS = [
    pytest.param(
        "rooms_conflicts",
        {"rooms": (ROOM_A,), "teachers": (TEACHER_B,)},
        {"room_id": str(ROOM_A), "room_name": "B101"},
        id="room",
    ),
    pytest.param(
        "teacher_conflicts",
        {"rooms": (ROOM_B,), "teachers": (TEACHER_A,)},
        {
            "teacher_id": str(TEACHER_A),
            "teacher_number": 1,
            "teacher_acronym": "AA",
            "teacher_name": "Ada Alpha",
        },
        id="teacher",
    ),
    pytest.param(
        "classes_conflicts",
        {"rooms": (ROOM_B,), "teachers": (TEACHER_B,), "class_subjects": ((CLASS_A, SUBJECT_B),)},
        {"class_id": str(CLASS_A), "class_code": "1LEIC01"},
        id="class",
    ),
]


@pytest.mark.parametrize(("conflicts_key", "resources", "identity"), CONFLICT_KINDS)
def test_overlap_created_by_a_move_is_a_conflict_of_the_shared_resource(
    auth_client: Client,
    dbs: ExportDBs,
    conflicts_key: str,
    resources: dict,
    identity: dict,
) -> None:
    # Session 1 stays at 08:30-09:30. Session 2 shares one resource with it and
    # moves from 14:00 to 09:00-10:00.
    still = seed_in_both(dbs, 1, initial={}, general={})
    moved = seed_in_both(
        dbs,
        2,
        initial={"start_time": 1400},
        general={"start_time": 900},
        **{"class_subjects": ((CLASS_B, SUBJECT_B),), **resources},
    )

    data = _export(auth_client, dbs)

    assert {key: value for key, value in data.items() if key.endswith("_conflicts")} == {
        "rooms_conflicts": [],
        "teacher_conflicts": [],
        "classes_conflicts": [],
        conflicts_key: [
            {
                **identity,
                "week": "2026-01-05",
                "weeks": ["2026-01-05"],
                "weekday": "monday",
                "start_time": 830,
                "duration": 3,
                "collisions": 2,
                "session_ids": [str(still), str(moved)],
                "subject_labels": ["ES (ES001)", "IA (IA001)"],
            },
        ],
    }
    assert [step["session_ids"] for step in data["modification_steps"]] == [[moved.hex]]


def test_overlap_removed_by_a_move_is_no_longer_a_conflict(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    # In the baseline both sessions overlap in room A, with teacher A and class A.
    seed_in_both(dbs, 1, initial={}, general={})
    seed_in_both(dbs, 2, initial={"start_time": 900}, general={"start_time": 1400})

    data = _export(auth_client, dbs)

    assert data == {
        **_empty_export(),
        "modification_steps": [
            _step(
                2,
                modifications={"start_time": {"old": 900, "new": 1400}},
                session=_snapshot(2, start_time=900),
            ),
        ],
    }


# ---------------------------------------------------------------------------
# -- Checked items
# ---------------------------------------------------------------------------


def test_checked_item_keys_are_listed_in_order(auth_client: Client, dbs: ExportDBs) -> None:
    keys = ("modification:b", "removed:c", "added:a")
    dbs.general.add_all([ExportChecklistItem(item_key=key) for key in keys])
    dbs.general.commit()

    data = _export(auth_client, dbs)

    assert data == {
        **_empty_export(),
        "checked_item_keys": ["added:a", "modification:b", "removed:c"],
    }


# ---------------------------------------------------------------------------
# -- Recomputation
# ---------------------------------------------------------------------------


def test_repeated_calls_return_the_same_export(auth_client: Client, dbs: ExportDBs) -> None:
    session_id = seed_in_both(dbs, 1, initial={}, general={"start_time": 1000})

    # More calls than SQLite allows databases attached to one connection.
    exports = [_export(auth_client, dbs) for _ in range(12)]

    assert [step["session_ids"] for step in exports[0]["modification_steps"]] == [[session_id.hex]]
    assert exports[1:] == [exports[0]] * 11


def test_export_follows_a_session_edited_through_the_api(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    session_id = seed_in_both(dbs, 1, initial={}, general={})

    assert _patch_session(auth_client, dbs, session_id, {"start_time": 1600}) == 200
    moved = _export(auth_client, dbs)
    assert _patch_session(auth_client, dbs, session_id, {"start_time": 830}) == 200
    moved_back = _export(auth_client, dbs)

    assert moved == {
        **_empty_export(),
        "modification_steps": [_step(1, modifications={"start_time": {"old": 830, "new": 1600}})],
    }
    # The export is the net difference from the baseline, not a history of edits.
    assert moved_back == _empty_export()


def test_added_session_is_reported_as_it_is_now(auth_client: Client, dbs: ExportDBs) -> None:
    session_id = seed_in_both(dbs, 1, initial=None, general={})

    assert _patch_session(auth_client, dbs, session_id, {"start_time": 1600}) == 200
    data = _export(auth_client, dbs)

    assert data == {
        **_empty_export(),
        "added_removed_sessions": {"added": [{**_record(1), "start_time": 1600}], "removed": []},
    }


def test_session_deleted_through_the_api_is_removed(auth_client: Client, dbs: ExportDBs) -> None:
    session_id = seed_in_both(dbs, 1, initial={}, general={})

    deleted = auth_client.delete(f"/api/projects/{dbs.project_id}/sessions/{session_id}")
    data = _export(auth_client, dbs)

    assert deleted.status_code == 200
    assert data == {
        **_empty_export(),
        "added_removed_sessions": {"added": [], "removed": [_record(1)]},
    }


def test_added_session_deleted_through_the_api_is_no_longer_reported(
    auth_client: Client,
    dbs: ExportDBs,
) -> None:
    session_id = seed_in_both(dbs, 1, initial=None, general={})

    before = _export(auth_client, dbs)
    deleted = auth_client.delete(f"/api/projects/{dbs.project_id}/sessions/{session_id}")
    after = _export(auth_client, dbs)

    assert before == {
        **_empty_export(),
        "added_removed_sessions": {"added": [_record(1)], "removed": []},
    }
    assert deleted.status_code == 200
    assert after == _empty_export()


# ---------------------------------------------------------------------------
# -- Project isolation
# ---------------------------------------------------------------------------


def test_each_project_exports_its_own_databases(
    auth_client: Client,
    dbs: ExportDBs,
    other_dbs: ExportDBs,
) -> None:
    # The same session, moved to a different time in each project.
    seed_in_both(dbs, 1, initial={}, general={"start_time": 1000})
    seed_in_both(other_dbs, 1, initial={}, general={"start_time": 1400})

    first = _export(auth_client, dbs)
    second = _export(auth_client, other_dbs)

    assert first == {
        **_empty_export(),
        "modification_steps": [_step(1, modifications={"start_time": {"old": 830, "new": 1000}})],
    }
    assert second == {
        **_empty_export(),
        "modification_steps": [_step(1, modifications={"start_time": {"old": 830, "new": 1400}})],
    }
