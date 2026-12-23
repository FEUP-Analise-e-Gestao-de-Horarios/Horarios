"""Integration tests for the session DELETE endpoint.

``DELETE /api/projects/<pk>/sessions/<sid>`` — remove a single session together
with its room, teacher and class/subject links.
"""

import uuid

from django.test import Client
from sqlalchemy import func, select

from src.projects.models import Project
from src.projects.projects_db.models._secondary_tables import session_rooms, session_teachers
from src.projects.projects_db.models.room import Room
from src.projects.projects_db.models.session import Session as SessionRow
from src.projects.projects_db.models.session_class_subject import SessionClassSubject
from src.projects.projects_db.models.teacher import Teacher
from tests.factories import (
    link_session_room,
    link_session_teacher,
    make_class,
    make_room,
    make_session,
    make_session_class_subject,
    make_subject,
    make_teacher,
    make_year,
)


def _url(project_id: int, session_id: object) -> str:
    return f"/api/projects/{project_id}/sessions/{session_id}"


def _count(project_db, table, session_column, session_id: uuid.UUID) -> int:
    return project_db.execute(
        select(func.count()).select_from(table).where(session_column == session_id),
    ).scalar_one()


# ---------------------------------------------------------------------------
# -- Auth / project / session existence
# ---------------------------------------------------------------------------


def test_unauthenticated_returns_401(project: Project, project_db) -> None:
    session_row = make_session(project_db)
    response = Client().delete(_url(project.pk, session_row.id))
    assert response.status_code == 401
    assert response.json()["error"] == "auth.not_authenticated"


def test_unknown_project_returns_404(auth_client: Client, project: Project) -> None:
    response = auth_client.delete(_url(project.pk + 1000, uuid.uuid7()))
    assert response.status_code == 404
    assert response.json()["error"] == "projects.not_found"


def test_unknown_session_returns_404(auth_client: Client, project: Project, project_db) -> None:
    response = auth_client.delete(_url(project.pk, uuid.uuid7()))
    assert response.status_code == 404
    assert response.json()["error"] == "projects.sessions.not_found"


# ---------------------------------------------------------------------------
# -- Deleting
# ---------------------------------------------------------------------------


def test_deletes_the_session_and_its_links(
    auth_client: Client,
    project: Project,
    project_db,
) -> None:
    session_row = make_session(project_db)
    session_id = session_row.id
    room_id = make_room(project_db).id
    teacher_id = make_teacher(project_db).id
    link_session_room(project_db, session_row=session_row, room=project_db.get(Room, room_id))
    link_session_teacher(
        project_db,
        session_row=session_row,
        teacher=project_db.get(Teacher, teacher_id),
    )
    year = make_year(project_db)
    make_session_class_subject(
        project_db,
        session_row=session_row,
        class_row=make_class(project_db, year=year),
        subject=make_subject(project_db, year=year),
    )

    response = auth_client.delete(_url(project.pk, session_id))

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "Session deleted successfully"
    assert body["data"] is None

    project_db.expire_all()
    assert _count(project_db, SessionRow, SessionRow.id, session_id) == 0
    assert _count(project_db, session_rooms, session_rooms.c.session_id, session_id) == 0
    assert _count(project_db, session_teachers, session_teachers.c.session_id, session_id) == 0
    assert _count(project_db, SessionClassSubject, SessionClassSubject.session_id, session_id) == 0
    # Only the links go: the room and the teacher themselves stay.
    assert project_db.get(Room, room_id) is not None
    assert project_db.get(Teacher, teacher_id) is not None


def test_leaves_other_sessions_untouched(auth_client: Client, project: Project, project_db) -> None:
    deleted = make_session(project_db, start_time=900)
    kept = make_session(project_db, start_time=1100)
    kept_id = kept.id
    link_session_room(project_db, session_row=kept, room=make_room(project_db))

    response = auth_client.delete(_url(project.pk, deleted.id))

    assert response.status_code == 200
    project_db.expire_all()
    assert _count(project_db, SessionRow, SessionRow.id, kept_id) == 1
    assert _count(project_db, session_rooms, session_rooms.c.session_id, kept_id) == 1


def test_deleting_twice_returns_404(auth_client: Client, project: Project, project_db) -> None:
    session_row = make_session(project_db)
    url = _url(project.pk, session_row.id)

    assert auth_client.delete(url).status_code == 200
    assert auth_client.delete(url).status_code == 404
