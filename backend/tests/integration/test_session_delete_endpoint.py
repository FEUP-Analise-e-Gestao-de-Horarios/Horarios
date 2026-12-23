"""Integration tests for the session DELETE endpoint.

``DELETE /api/projects/<pk>/sessions/<sid>`` removes a single session from the
project's current timetable together with its room, teacher and class/subject
links. The rooms, teachers, classes and subjects themselves stay, and so does
every other session, including the same block's sessions in other weeks.
"""

from django.test import Client
from pytest import mark
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.projects.models import Project
from src.projects.projects_db.models import Class, Room, SessionClassSubject, Subject, Teacher
from src.projects.projects_db.models import Session as SessionRow
from src.projects.projects_db.models._secondary_tables import session_rooms, session_teachers
from tests.factories import make_session
from tests.integration._export_seed import (
    CLASS_A,
    CLASS_B,
    ROOM_A,
    ROOM_B,
    SUBJECT_A,
    SUBJECT_B,
    TEACHER_A,
    TEACHER_B,
    WEEK_2,
    seed_reference_data,
    seed_session,
    uid,
)
from tests.integration.conftest import ExportDBs

TARGET = uid(100)
SIBLING = uid(101)
UNRELATED = uid(102)
BLOCK = uid(200)
OTHER_BLOCK = uid(201)

# What ``_session_rows`` reports with no session at all, and with only ``TARGET`` seeded.
NO_ROWS: dict[str, set] = {
    "sessions": set(),
    "rooms": set(),
    "teachers": set(),
    "class_subjects": set(),
}
TARGET_ROWS: dict[str, set] = {
    "sessions": {TARGET},
    "rooms": {(TARGET, ROOM_A), (TARGET, ROOM_B)},
    "teachers": {(TARGET, TEACHER_A), (TARGET, TEACHER_B)},
    "class_subjects": {(TARGET, CLASS_A, SUBJECT_A), (TARGET, CLASS_B, SUBJECT_A)},
}


def _url(project_id: int, session_id: object) -> str:
    return f"/api/projects/{project_id}/sessions/{session_id}"


def _seed_target(db: Session) -> None:
    """Seed the reference data and ``TARGET``, a session with two links of each kind."""
    seed_reference_data(db)
    seed_session(
        db,
        session_id=TARGET,
        start_time=830,
        original_block_id=BLOCK,
        rooms=(ROOM_A, ROOM_B),
        teachers=(TEACHER_A, TEACHER_B),
        class_subjects=((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_A)),
    )


def _session_rows(db: Session) -> dict[str, set]:
    """The session table and its three link tables, read straight from the database."""
    db.rollback()  # end any open read so the endpoint's commit is visible
    return {
        "sessions": set(db.scalars(select(SessionRow.id))),
        "rooms": {tuple(row) for row in db.execute(select(session_rooms))},
        "teachers": {tuple(row) for row in db.execute(select(session_teachers))},
        "class_subjects": {
            (link.session_id, link.class_id, link.subject_id)
            for link in db.scalars(select(SessionClassSubject))
        },
    }


# ---------------------------------------------------------------------------
# -- Auth / project / session existence
# ---------------------------------------------------------------------------


def test_unauthenticated_returns_401_and_deletes_nothing(
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)

    response = Client().delete(_url(project.pk, TARGET))

    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"
    assert _session_rows(project_db) == TARGET_ROWS


def test_unknown_project_returns_404(auth_client: Client, project: Project) -> None:
    response = auth_client.delete(_url(project.pk + 1000, TARGET))

    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


def test_unauthenticated_request_for_an_unknown_project_returns_401(project: Project) -> None:
    response = Client().delete(_url(project.pk + 1000, TARGET))

    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


def test_unknown_session_returns_404_and_deletes_nothing(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)
    unknown = uid(999)

    response = auth_client.delete(_url(project.pk, unknown))

    assert response.status_code == 404
    assert response.json() == {
        "error": "projects.sessions.not_found",
        "message": "Session not found: 00000000-0000-0000-0000-0000000003e7.",
    }
    assert _session_rows(project_db) == TARGET_ROWS


@mark.parametrize(
    "session_id",
    ["not-a-uuid", "100", "00000000-0000-0000-0000-00000000006"],
)
def test_malformed_session_id_returns_404_and_deletes_nothing(
    auth_client: Client,
    project: Project,
    project_db: Session,
    session_id: str,
) -> None:
    _seed_target(project_db)

    response = auth_client.delete(_url(project.pk, session_id))

    assert response.status_code == 404
    assert _session_rows(project_db) == TARGET_ROWS


def test_non_owner_can_delete(
    other_auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)

    response = other_auth_client.delete(_url(project.pk, TARGET))

    assert response.status_code == 200
    assert _session_rows(project_db) == NO_ROWS


# ---------------------------------------------------------------------------
# -- Deleting
# ---------------------------------------------------------------------------


def test_deleting_returns_a_success_envelope_without_data(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)

    response = auth_client.delete(_url(project.pk, TARGET))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"timestamp", "message", "data"}
    assert body["message"] == "Session deleted successfully"
    assert body["data"] is None


def test_deletes_the_session_and_all_its_links(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)

    auth_client.delete(_url(project.pk, TARGET))

    assert _session_rows(project_db) == NO_ROWS


def test_keeps_the_rooms_teachers_classes_and_subjects_of_the_deleted_session(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)

    response = auth_client.delete(_url(project.pk, TARGET))

    assert response.status_code == 200
    project_db.rollback()
    assert set(project_db.scalars(select(Room.id))) == {ROOM_A, ROOM_B}
    assert set(project_db.scalars(select(Teacher.id))) == {TEACHER_A, TEACHER_B}
    assert set(project_db.scalars(select(Class.id))) == {CLASS_A, CLASS_B}
    assert set(project_db.scalars(select(Subject.id))) == {SUBJECT_A, SUBJECT_B}


def test_session_without_any_links_can_be_deleted(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    make_session(project_db, id=TARGET)

    response = auth_client.delete(_url(project.pk, TARGET))

    assert response.status_code == 200
    assert _session_rows(project_db) == NO_ROWS


def test_leaves_other_sessions_and_their_links_untouched(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)
    # The same block one week later, sharing every room, teacher and class of the target.
    seed_session(
        project_db,
        session_id=SIBLING,
        week=WEEK_2,
        start_time=830,
        original_block_id=BLOCK,
        rooms=(ROOM_A, ROOM_B),
        teachers=(TEACHER_A, TEACHER_B),
        class_subjects=((CLASS_A, SUBJECT_A), (CLASS_B, SUBJECT_A)),
    )
    seed_session(
        project_db,
        session_id=UNRELATED,
        start_time=1400,
        original_block_id=OTHER_BLOCK,
        rooms=(ROOM_B,),
        teachers=(TEACHER_B,),
        class_subjects=((CLASS_B, SUBJECT_B),),
    )

    response = auth_client.delete(_url(project.pk, TARGET))

    assert response.status_code == 200
    assert _session_rows(project_db) == {
        "sessions": {SIBLING, UNRELATED},
        "rooms": {(SIBLING, ROOM_A), (SIBLING, ROOM_B), (UNRELATED, ROOM_B)},
        "teachers": {(SIBLING, TEACHER_A), (SIBLING, TEACHER_B), (UNRELATED, TEACHER_B)},
        "class_subjects": {
            (SIBLING, CLASS_A, SUBJECT_A),
            (SIBLING, CLASS_B, SUBJECT_A),
            (UNRELATED, CLASS_B, SUBJECT_B),
        },
    }


def test_deleting_twice_returns_404_the_second_time(
    auth_client: Client,
    project: Project,
    project_db: Session,
) -> None:
    _seed_target(project_db)
    url = _url(project.pk, TARGET)

    first = auth_client.delete(url)
    second = auth_client.delete(url)

    assert first.status_code == 200
    assert second.status_code == 404
    assert second.json()["error"] == "projects.sessions.not_found"


# ---------------------------------------------------------------------------
# -- Only the current timetable of this project is touched
# ---------------------------------------------------------------------------


def test_baseline_database_keeps_the_session(auth_client: Client, export_dbs: ExportDBs) -> None:
    for db in (export_dbs.initial, export_dbs.general):
        _seed_target(db)

    response = auth_client.delete(_url(export_dbs.project_id, TARGET))

    assert response.status_code == 200
    assert _session_rows(export_dbs.general) == NO_ROWS
    assert _session_rows(export_dbs.initial) == TARGET_ROWS


def test_session_with_the_same_id_in_another_project_is_kept(
    auth_client: Client,
    project: Project,
    project_db: Session,
    second_project: Project,
    second_project_db: Session,
) -> None:
    _seed_target(project_db)
    _seed_target(second_project_db)

    response = auth_client.delete(_url(project.pk, TARGET))

    assert response.status_code == 200
    assert _session_rows(project_db) == NO_ROWS
    assert _session_rows(second_project_db) == TARGET_ROWS
