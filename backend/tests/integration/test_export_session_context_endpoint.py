"""Integration tests for ``GET /api/projects/<pk>/export/session-context``.

``ProjectExportSessionContextView`` returns, for the classes, rooms and teachers
an added or removed session involves, a title, a subtitle, the resource's
timetable as week blocks and its red blocks. An added session is read from the
current (general) database; a removed one only exists in the baseline (initial)
database, so ``change`` picks which of the two is read. Ids are sent as repeated
query keys (``room_ids=<id>&room_ids=<id>``).
"""

import uuid
from collections.abc import Callable

from django.http import HttpResponse
from django.test import Client
from pytest import mark, param

from src.projects.models import Project
from src.projects.projects_db.models import Class, Room, Teacher
from src.projects.projects_db.schemas.weekday import WeekDay
from tests.factories import (
    make_class,
    make_class_red_block,
    make_degree,
    make_room,
    make_room_red_block,
    make_subject,
    make_teacher,
    make_teacher_red_block,
    make_year,
)
from tests.integration._export_seed import (
    CLASS_A,
    CLASS_B,
    DEGREE_ID,
    ROOM_A,
    ROOM_B,
    SUBJECT_A,
    TEACHER_A,
    TEACHER_B,
    WEEK,
    WEEK_2,
    WEEK_3,
    YEAR_ID,
    seed_reference_data,
    seed_session,
    uid,
)
from tests.integration.conftest import ExportDBs

KINDS = ("classes", "rooms", "teachers")
EMPTY: dict[str, list] = {"classes": [], "rooms": [], "teachers": []}
A_IDS = {"class_ids": [CLASS_A], "room_ids": [ROOM_A], "teacher_ids": [TEACHER_A]}
B_IDS = {"class_ids": [CLASS_B], "room_ids": [ROOM_B], "teacher_ids": [TEACHER_B]}
ALL_IDS = {
    "class_ids": [CLASS_A, CLASS_B],
    "room_ids": [ROOM_A, ROOM_B],
    "teacher_ids": [TEACHER_A, TEACHER_B],
}

S100 = str(uid(100))
S101 = str(uid(101))
S102 = str(uid(102))
S103 = str(uid(103))


def _url(project_id: int) -> str:
    return f"/api/projects/{project_id}/export/session-context"


def _get(client: Client, project_id: int, **params: object) -> HttpResponse:
    """GET the endpoint; list values are sent as repeated query keys."""
    return client.get(_url(project_id), params)


def _ids(data: dict) -> dict[str, list[str]]:
    """The resource ids of each kind, in response order."""
    return {kind: [resource["id"] for resource in data[kind]] for kind in KINDS}


def _blocks(resource: dict) -> list[tuple[list[str], list[str]]]:
    """Each week block of a resource as ``(weeks, sorted session ids)``."""
    return [
        (block["weeks"], sorted(session["id"] for session in block["sessions"]))
        for block in resource["blocks"]
    ]


def _blocks_by_resource(data: dict) -> dict[str, list[list[tuple[list[str], list[str]]]]]:
    """``_blocks`` of every returned resource, per kind and in response order."""
    return {kind: [_blocks(resource) for resource in data[kind]] for kind in KINDS}


def _red_blocks(resource: dict) -> list[dict]:
    return sorted(resource["red_blocks"], key=lambda block: block["id"])


# ---------------------------------------------------------------------------
# -- Auth / project guards
# ---------------------------------------------------------------------------


def test_unauthenticated_returns_401(project: Project) -> None:
    response = _get(Client(), project.pk, change="added")

    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


def test_unknown_project_returns_404(auth_client: Client, project: Project) -> None:
    response = _get(auth_client, project.pk + 1000, change="added")

    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


def test_unauthenticated_request_for_an_unknown_project_returns_401(project: Project) -> None:
    response = _get(Client(), project.pk + 1000, change="added")

    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


@mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_unsupported_method_returns_405(
    auth_client: Client,
    export_dbs: ExportDBs,
    method: str,
) -> None:
    response = auth_client.generic(method, f"{_url(export_dbs.project_id)}?change=added")

    assert response.status_code == 405


# ---------------------------------------------------------------------------
# -- Query validation
# ---------------------------------------------------------------------------


@mark.parametrize(
    ("params", "message_start"),
    [
        param({}, "change: ", id="no-params"),
        param({"room_ids": [ROOM_A]}, "change: ", id="ids-without-change"),
        param({"change": "moved"}, "change: ", id="unknown-change"),
        param({"change": "ADDED"}, "change: ", id="change-in-upper-case"),
        param({"change": ""}, "change: ", id="empty-change"),
        param({"change": "added", "class_ids": ["not-a-uuid"]}, "class_ids.0: ", id="bad-class-id"),
        param({"change": "added", "room_ids": ["not-a-uuid"]}, "room_ids.0: ", id="bad-room-id"),
        param(
            {"change": "added", "teacher_ids": ["not-a-uuid"]},
            "teacher_ids.0: ",
            id="bad-teacher-id",
        ),
        param(
            {"change": "removed", "room_ids": [ROOM_A, "not-a-uuid"]},
            "room_ids.1: ",
            id="one-bad-id-among-good-ones",
        ),
        param(
            {"change": "added", "room_ids": [f"{ROOM_A},{ROOM_B}"]},
            "room_ids.0: ",
            id="comma-separated-ids",
        ),
        param({"change": "added", "room_ids": [""]}, "room_ids.0: ", id="empty-id"),
    ],
)
def test_invalid_query_returns_400(
    auth_client: Client,
    export_dbs: ExportDBs,
    params: dict,
    message_start: str,
) -> None:
    seed_reference_data(export_dbs.general)

    response = _get(auth_client, export_dbs.project_id, **params)

    assert response.status_code == 400
    error = response.json()
    assert set(error) == {"error", "message"}
    assert error["error"] == "generic.invalid_body"
    assert error["message"].startswith(message_start)


# ---------------------------------------------------------------------------
# -- Which database is read
# ---------------------------------------------------------------------------


@mark.parametrize(
    ("change", "session_ids"),
    [
        param("removed", [S100, S102], id="removed-reads-the-baseline"),
        param("added", [S100, S103], id="added-reads-the-current-timetable"),
    ],
)
def test_change_selects_the_database_the_timetables_are_read_from(
    auth_client: Client,
    export_dbs: ExportDBs,
    change: str,
    session_ids: list[str],
) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        seed_session(db, session_id=uid(100), start_time=830, original_block_id=uid(200))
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
    )

    response = _get(auth_client, export_dbs.project_id, change=change, **A_IDS)

    assert response.status_code == 200
    blocks = [(["2026-01-05"], session_ids)]
    assert _blocks_by_resource(response.json()["data"]) == {
        "classes": [blocks],
        "rooms": [blocks],
        "teachers": [blocks],
    }


# ---------------------------------------------------------------------------
# -- Which resources are returned
# ---------------------------------------------------------------------------


def test_no_ids_returns_empty_lists(auth_client: Client, export_dbs: ExportDBs) -> None:
    seed_reference_data(export_dbs.general)
    seed_session(
        export_dbs.general,
        session_id=uid(100),
        start_time=830,
        original_block_id=uid(200),
    )

    response = _get(auth_client, export_dbs.project_id, change="added")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"timestamp", "message", "data"}
    assert body["message"] == "Export session context retrieved successfully"
    assert body["data"] == EMPTY


@mark.parametrize(
    ("query_key", "kind", "resource_id"),
    [
        ("class_ids", "classes", CLASS_A),
        ("room_ids", "rooms", ROOM_A),
        ("teacher_ids", "teachers", TEACHER_A),
    ],
)
def test_only_the_requested_kind_is_returned(
    auth_client: Client,
    export_dbs: ExportDBs,
    query_key: str,
    kind: str,
    resource_id: uuid.UUID,
) -> None:
    seed_reference_data(export_dbs.general)
    seed_session(
        export_dbs.general,
        session_id=uid(100),
        start_time=830,
        original_block_id=uid(200),
    )

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        **{query_key: [resource_id]},
    )

    assert response.status_code == 200
    assert _ids(response.json()["data"]) == EMPTY | {kind: [str(resource_id)]}


def test_resources_are_returned_in_request_order(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    seed_reference_data(export_dbs.general)

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[CLASS_B, CLASS_A],
        room_ids=[ROOM_B, ROOM_A],
        teacher_ids=[TEACHER_B, TEACHER_A],
    )

    assert _ids(response.json()["data"]) == {
        "classes": [str(CLASS_B), str(CLASS_A)],
        "rooms": [str(ROOM_B), str(ROOM_A)],
        "teachers": [str(TEACHER_B), str(TEACHER_A)],
    }


def test_unknown_ids_are_skipped(auth_client: Client, export_dbs: ExportDBs) -> None:
    seed_reference_data(export_dbs.general)
    unknown, other_unknown = uid(998), uid(999)

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[unknown, CLASS_B, other_unknown, CLASS_A],
        room_ids=[unknown, ROOM_B, other_unknown, ROOM_A],
        teacher_ids=[unknown, TEACHER_B, other_unknown, TEACHER_A],
    )

    assert response.status_code == 200
    assert _ids(response.json()["data"]) == {
        "classes": [str(CLASS_B), str(CLASS_A)],
        "rooms": [str(ROOM_B), str(ROOM_A)],
        "teachers": [str(TEACHER_B), str(TEACHER_A)],
    }


def test_only_unknown_ids_returns_empty_lists(auth_client: Client, export_dbs: ExportDBs) -> None:
    seed_reference_data(export_dbs.general)
    unknown = uid(999)

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[unknown],
        room_ids=[unknown],
        teacher_ids=[unknown],
    )

    assert response.status_code == 200
    assert response.json()["data"] == EMPTY


@mark.parametrize(
    "form",
    [param(str, id="hyphenated"), param(lambda value: value.hex, id="without-hyphens")],
)
def test_ids_are_accepted_with_and_without_hyphens(
    auth_client: Client,
    export_dbs: ExportDBs,
    form: Callable[[uuid.UUID], str],
) -> None:
    seed_reference_data(export_dbs.general)

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[form(CLASS_B)],
        room_ids=[form(ROOM_B)],
        teacher_ids=[form(TEACHER_B)],
    )

    assert response.status_code == 200
    assert _ids(response.json()["data"]) == {
        "classes": [str(CLASS_B)],
        "rooms": [str(ROOM_B)],
        "teachers": [str(TEACHER_B)],
    }


# ---------------------------------------------------------------------------
# -- Title and subtitle
# ---------------------------------------------------------------------------


def test_class_is_titled_by_its_code_with_its_degree_and_year_as_subtitle(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    general = export_dbs.general
    bachelor = make_degree(general, acronym="LEIC", name="Licenciatura em Engenharia Informática")
    master = make_degree(general, acronym="MEIC", name="Mestrado em Engenharia Informática")
    third_year = make_year(general, degree=bachelor, number=3)
    first_year = make_year(general, degree=master, number=1)
    make_class(general, id=CLASS_A, year=third_year, code="3LEIC05")
    make_class(general, id=CLASS_B, year=first_year, code="1MEIC02")

    response = _get(
        auth_client,
        export_dbs.project_id,
        change="added",
        class_ids=[CLASS_A, CLASS_B],
    )

    assert response.json()["data"] == {
        "classes": [
            {
                "id": str(CLASS_A),
                "kind": "class",
                "title": "3LEIC05",
                "subtitle": "Licenciatura em Engenharia Informática · 3º ano",
                "blocks": [],
                "red_blocks": [],
            },
            {
                "id": str(CLASS_B),
                "kind": "class",
                "title": "1MEIC02",
                "subtitle": "Mestrado em Engenharia Informática · 1º ano",
                "blocks": [],
                "red_blocks": [],
            },
        ],
        "rooms": [],
        "teachers": [],
    }


@mark.parametrize(
    ("type_", "size", "seats", "subtitle"),
    [
        param("PCs", "Media", "16", "PCs · Media · 16 lugares", id="all"),
        param(None, "Media", "16", "Media · 16 lugares", id="no-type"),
        param("PCs", None, "16", "PCs · 16 lugares", id="no-size"),
        param("PCs", "Media", None, "PCs · Media", id="no-seats"),
        param("PCs", None, None, "PCs", id="only-type"),
        param(None, "Media", None, "Media", id="only-size"),
        param(None, None, "< 15", "< 15 lugares", id="only-seats"),
        param(None, None, None, "", id="none"),
    ],
)
def test_room_is_titled_by_its_name_with_the_details_it_has_as_subtitle(
    auth_client: Client,
    export_dbs: ExportDBs,
    type_: str | None,
    size: str | None,
    seats: str | None,
    subtitle: str,
) -> None:
    make_room(export_dbs.general, id=ROOM_A, name="B232", type=type_, size=size, seats=seats)

    response = _get(auth_client, export_dbs.project_id, change="added", room_ids=[ROOM_A])

    assert response.json()["data"] == {
        "classes": [],
        "rooms": [
            {
                "id": str(ROOM_A),
                "kind": "room",
                "title": "B232",
                "subtitle": subtitle,
                "blocks": [],
                "red_blocks": [],
            },
        ],
        "teachers": [],
    }


@mark.parametrize(
    ("acronym", "title"),
    [
        param("RCS", "RCS", id="acronym"),
        param("", "Rui Costa Silva", id="no-acronym-falls-back-to-the-name"),
    ],
)
def test_teacher_is_titled_by_acronym_with_the_name_as_subtitle(
    auth_client: Client,
    export_dbs: ExportDBs,
    acronym: str,
    title: str,
) -> None:
    make_teacher(
        export_dbs.general,
        id=TEACHER_A,
        number=4021,
        acronym=acronym,
        name="Rui Costa Silva",
    )

    response = _get(auth_client, export_dbs.project_id, change="added", teacher_ids=[TEACHER_A])

    assert response.json()["data"] == {
        "classes": [],
        "rooms": [],
        "teachers": [
            {
                "id": str(TEACHER_A),
                "kind": "teacher",
                "title": title,
                "subtitle": "Rui Costa Silva",
                "blocks": [],
                "red_blocks": [],
            },
        ],
    }


# ---------------------------------------------------------------------------
# -- Blocks
# ---------------------------------------------------------------------------


def test_block_sessions_carry_their_full_details(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    general = export_dbs.general
    degree = make_degree(general, id=DEGREE_ID, acronym="LEIC", name="Licenciatura em Informática")
    year = make_year(general, degree=degree, id=YEAR_ID, number=3)
    make_subject(
        general,
        year=year,
        id=SUBJECT_A,
        number=7,
        code="CG001",
        acronym="CG",
        name="Computação Gráfica",
    )
    make_class(general, year=year, id=CLASS_A, code="3LEIC05", shift=2)
    make_room(general, id=ROOM_A, name="B232", type="PCs", size="Media", seats="16")
    make_teacher(general, id=TEACHER_A, number=4021, acronym="RCS", name="Rui Costa Silva")
    seed_session(
        general,
        session_id=uid(100),
        start_time=1030,
        original_block_id=uid(200),
        weekday=WeekDay.THURSDAY,
        duration=3,
        type_="PL",
    )

    response = _get(auth_client, export_dbs.project_id, change="added", **A_IDS)

    assert response.status_code == 200
    blocks = [
        {
            "weeks": ["2026-01-05"],
            "sessions": [
                {
                    "id": S100,
                    "original_block_id": str(uid(200)),
                    "week": "2026-01-05",
                    "weekday": "thursday",
                    "start_time": 1030,
                    "duration": 3,
                    "type": "PL",
                    "rooms": [
                        {
                            "id": str(ROOM_A),
                            "name": "B232",
                            "type": "PCs",
                            "size": "Media",
                            "seats": "16",
                        },
                    ],
                    "teachers": [
                        {
                            "id": str(TEACHER_A),
                            "number": 4021,
                            "acronym": "RCS",
                            "name": "Rui Costa Silva",
                        },
                    ],
                    "subjects": [
                        {
                            "id": str(SUBJECT_A),
                            "number": 7,
                            "code": "CG001",
                            "acronym": "CG",
                            "name": "Computação Gráfica",
                        },
                    ],
                    "classes": [
                        {
                            "id": str(CLASS_A),
                            "year_id": str(YEAR_ID),
                            "code": "3LEIC05",
                            "shift": 2,
                        },
                    ],
                },
            ],
        },
    ]
    assert response.json()["data"] == {
        "classes": [
            {
                "id": str(CLASS_A),
                "kind": "class",
                "title": "3LEIC05",
                "subtitle": "Licenciatura em Informática · 3º ano",
                "blocks": blocks,
                "red_blocks": [],
            },
        ],
        "rooms": [
            {
                "id": str(ROOM_A),
                "kind": "room",
                "title": "B232",
                "subtitle": "PCs · Media · 16 lugares",
                "blocks": blocks,
                "red_blocks": [],
            },
        ],
        "teachers": [
            {
                "id": str(TEACHER_A),
                "kind": "teacher",
                "title": "RCS",
                "subtitle": "Rui Costa Silva",
                "blocks": blocks,
                "red_blocks": [],
            },
        ],
    }


def test_resource_without_sessions_has_no_blocks(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    seed_reference_data(export_dbs.general)
    seed_session(
        export_dbs.general,
        session_id=uid(100),
        start_time=830,
        original_block_id=uid(200),
    )

    response = _get(auth_client, export_dbs.project_id, change="added", **B_IDS)

    assert _blocks_by_resource(response.json()["data"]) == {
        "classes": [[]],
        "rooms": [[]],
        "teachers": [[]],
    }


def test_each_resource_lists_only_its_own_sessions(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    general = export_dbs.general
    seed_reference_data(general)
    seed_session(general, session_id=uid(100), start_time=830, original_block_id=uid(200))
    seed_session(
        general,
        session_id=uid(101),
        start_time=1030,
        original_block_id=uid(201),
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_A),),
    )
    # Class A and teacher A again, but in room B.
    seed_session(
        general,
        session_id=uid(102),
        start_time=1400,
        original_block_id=uid(202),
        rooms=(ROOM_B,),
    )

    response = _get(auth_client, export_dbs.project_id, change="added", **ALL_IDS)

    week = ["2026-01-05"]
    assert _blocks_by_resource(response.json()["data"]) == {
        "classes": [[(week, [S100, S102])], [(week, [S101])]],
        "rooms": [[(week, [S100])], [(week, [S101, S102])]],
        "teachers": [[(week, [S100, S102])], [(week, [S101])]],
    }


def test_session_with_several_resources_appears_once_for_each_of_them(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    seed_reference_data(export_dbs.general)
    seed_session(
        export_dbs.general,
        session_id=uid(100),
        start_time=830,
        original_block_id=uid(200),
        rooms=(ROOM_A, ROOM_B),
        teachers=(TEACHER_A, TEACHER_B),
        class_subjects=((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_A)),
    )

    response = _get(auth_client, export_dbs.project_id, change="added", **ALL_IDS)

    blocks = [(["2026-01-05"], [S100])]
    data = response.json()["data"]
    assert _blocks_by_resource(data) == {
        "classes": [blocks, blocks],
        "rooms": [blocks, blocks],
        "teachers": [blocks, blocks],
    }
    session = data["classes"][0]["blocks"][0]["sessions"][0]
    assert sorted(class_["id"] for class_ in session["classes"]) == [str(CLASS_A), str(CLASS_B)]
    assert [subject["id"] for subject in session["subjects"]] == [str(SUBJECT_A)]
    assert sorted(room["id"] for room in session["rooms"]) == [str(ROOM_A), str(ROOM_B)]
    assert sorted(teacher["id"] for teacher in session["teachers"]) == [
        str(TEACHER_A),
        str(TEACHER_B),
    ]


def test_weeks_with_the_same_timetable_share_one_block(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    general = export_dbs.general
    seed_reference_data(general)
    # Seeded out of order: the block still lists its weeks chronologically.
    for session_id, week in ((uid(101), WEEK_2), (uid(102), WEEK_3), (uid(100), WEEK)):
        seed_session(
            general,
            session_id=session_id,
            week=week,
            start_time=830,
            original_block_id=uid(200),
        )

    response = _get(auth_client, export_dbs.project_id, change="added", **A_IDS)

    # The block shows the sessions of its first week.
    blocks = [(["2026-01-05", "2026-01-12", "2026-01-19"], [S100])]
    assert _blocks_by_resource(response.json()["data"]) == {
        "classes": [blocks],
        "rooms": [blocks],
        "teachers": [blocks],
    }


def test_week_with_a_different_timetable_starts_a_new_block(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    general = export_dbs.general
    seed_reference_data(general)
    for session_id, week, start_time in (
        (uid(102), WEEK_3, 1400),
        (uid(100), WEEK, 830),
        (uid(101), WEEK_2, 830),
    ):
        seed_session(
            general,
            session_id=session_id,
            week=week,
            start_time=start_time,
            original_block_id=uid(200),
        )

    response = _get(auth_client, export_dbs.project_id, change="added", **A_IDS)

    blocks = [(["2026-01-05", "2026-01-12"], [S100]), (["2026-01-19"], [S102])]
    assert _blocks_by_resource(response.json()["data"]) == {
        "classes": [blocks],
        "rooms": [blocks],
        "teachers": [blocks],
    }


# ---------------------------------------------------------------------------
# -- Red blocks
# ---------------------------------------------------------------------------


def test_each_resource_carries_its_own_red_blocks(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    general = export_dbs.general
    seed_reference_data(general)
    make_class_red_block(
        general,
        class_row=general.get(Class, CLASS_B),
        id=uid(600),
        hour=1100,
        weekday=WeekDay.FRIDAY,
    )
    for block_id, hour in ((uid(601), 900), (uid(602), 1000)):
        make_room_red_block(
            general,
            room=general.get(Room, ROOM_B),
            id=block_id,
            hour=hour,
            weekday=WeekDay.MONDAY,
        )
    make_teacher_red_block(
        general,
        teacher=general.get(Teacher, TEACHER_B),
        id=uid(603),
        hour=1400,
        weekday=WeekDay.WEDNESDAY,
    )
    # Red blocks of the other class, room and teacher.
    make_class_red_block(general, class_row=general.get(Class, CLASS_A), id=uid(610))
    make_room_red_block(general, room=general.get(Room, ROOM_A), id=uid(611))
    make_teacher_red_block(general, teacher=general.get(Teacher, TEACHER_A), id=uid(612))

    response = _get(auth_client, export_dbs.project_id, change="added", **B_IDS)

    data = response.json()["data"]
    assert _red_blocks(data["classes"][0]) == [
        {"id": str(uid(600)), "hour": 1100, "weekday": "friday"},
    ]
    assert _red_blocks(data["rooms"][0]) == [
        {"id": str(uid(601)), "hour": 900, "weekday": "monday"},
        {"id": str(uid(602)), "hour": 1000, "weekday": "monday"},
    ]
    assert _red_blocks(data["teachers"][0]) == [
        {"id": str(uid(603)), "hour": 1400, "weekday": "wednesday"},
    ]


def test_red_blocks_are_read_from_the_baseline_for_a_removed_session(
    auth_client: Client,
    export_dbs: ExportDBs,
) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
    make_room_red_block(
        export_dbs.initial,
        room=export_dbs.initial.get(Room, ROOM_A),
        id=uid(600),
        hour=900,
        weekday=WeekDay.TUESDAY,
    )
    make_room_red_block(
        export_dbs.general,
        room=export_dbs.general.get(Room, ROOM_A),
        id=uid(601),
        hour=1500,
        weekday=WeekDay.SATURDAY,
    )

    response = _get(auth_client, export_dbs.project_id, change="removed", room_ids=[ROOM_A])

    assert response.json()["data"]["rooms"][0]["red_blocks"] == [
        {"id": str(uid(600)), "hour": 900, "weekday": "tuesday"},
    ]
