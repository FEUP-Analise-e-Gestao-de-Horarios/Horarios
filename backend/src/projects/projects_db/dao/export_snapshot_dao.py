from collections import defaultdict
from collections.abc import Collection
from datetime import date
from typing import TypedDict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from src.projects.projects_db.models._secondary_tables import session_rooms, session_teachers
from src.projects.projects_db.models.class_ import Class
from src.projects.projects_db.models.room import Room
from src.projects.projects_db.models.session import Session as SessionModel
from src.projects.projects_db.models.session_class_subject import SessionClassSubject
from src.projects.projects_db.models.subject import Subject
from src.projects.projects_db.models.teacher import Teacher
from src.projects.projects_db.schemas.weekday import WeekDay


class RoomSnapshot(TypedDict):
    """One room of a session snapshot."""

    room_id: str
    room_name: str
    room_type: str | None
    room_size: str | None
    room_seats: str | None


class TeacherSnapshot(TypedDict):
    """One teacher of a session snapshot."""

    number: int
    name: str
    acronym: str


class SubjectSnapshot(TypedDict):
    """One subject of a session snapshot."""

    name: str
    acronym: str
    code: str


class SessionSnapshot(TypedDict):
    """One session with its rooms, teachers, classes and subjects, as the exporter shows it.

    The ``*_ids`` fields hold each id as its 32-character hex string.
    """

    id: UUID
    start_time: int
    duration: int
    weekday: WeekDay
    week: date
    original_block_id: UUID
    room_ids: tuple[str, ...]
    rooms: list[str]
    room_details: tuple[RoomSnapshot, ...]
    teacher_ids: tuple[str, ...]
    teachers: tuple[TeacherSnapshot, ...]
    class_ids: tuple[str, ...]
    classes: list[str]
    subjects: tuple[SubjectSnapshot, ...]


class ExportSnapshotDAO:
    """Data access object for the session snapshots the exporter builds its steps from.

    Not a ``BaseDAO`` subclass: it only reads, and returns plain snapshot dicts
    assembled from several tables instead of model instances.
    """

    def __init__(self, session: DBSession) -> None:
        self.session = session

    def get_session_snapshots(self, session_ids: Collection[UUID]) -> dict[UUID, SessionSnapshot]:
        """Return a snapshot of each given session, keyed by session id."""
        if not session_ids:
            return {}

        rows = self.session.execute(
            select(
                SessionModel.id,
                SessionModel.start_time,
                SessionModel.duration,
                SessionModel.weekday,
                SessionModel.week,
                SessionModel.original_block_id,
            ).where(SessionModel.id.in_(session_ids)),
        ).all()

        snapshots: dict[UUID, SessionSnapshot] = {
            row.id: {
                "id": row.id,
                "start_time": row.start_time,
                "duration": row.duration,
                "weekday": row.weekday,
                "week": row.week,
                "original_block_id": row.original_block_id,
                "room_ids": (),
                "rooms": [],
                "room_details": (),
                "teacher_ids": (),
                "teachers": (),
                "subjects": (),
                "class_ids": (),
                "classes": [],
            }
            for row in rows
        }
        if not snapshots:
            return {}

        snapshot_ids = tuple(snapshots)
        self._attach_rooms(snapshots, snapshot_ids)
        self._attach_teachers(snapshots, snapshot_ids)
        self._attach_class_subjects(snapshots, snapshot_ids)
        return snapshots

    def _attach_rooms(
        self,
        snapshots: dict[UUID, SessionSnapshot],
        session_ids: tuple[UUID, ...],
    ) -> None:
        """Attach normalized room ids and room names to loaded session snapshots."""
        rows = self.session.execute(
            select(
                session_rooms.c.session_id,
                Room.id,
                Room.name,
                Room.type,
                Room.size,
                Room.seats,
            )
            .join(Room, Room.id == session_rooms.c.room_id)
            .where(session_rooms.c.session_id.in_(session_ids))
            .order_by(session_rooms.c.session_id, Room.name, Room.id),
        ).all()

        room_ids_by_session: dict[UUID, list[str]] = defaultdict(list)
        rooms_by_session: dict[UUID, list[str]] = defaultdict(list)
        room_details_by_session: dict[UUID, list[RoomSnapshot]] = defaultdict(list)
        for row in rows:
            room_id = row.id.hex
            room_ids_by_session[row.session_id].append(room_id)
            rooms_by_session[row.session_id].append(row.name)
            room_details_by_session[row.session_id].append(
                {
                    "room_id": room_id,
                    "room_name": row.name,
                    "room_type": row.type,
                    "room_size": row.size,
                    "room_seats": row.seats,
                },
            )

        for session_id, snapshot in snapshots.items():
            snapshot["room_ids"] = tuple(room_ids_by_session[session_id])
            snapshot["rooms"] = rooms_by_session[session_id]
            snapshot["room_details"] = tuple(room_details_by_session[session_id])

    def _attach_teachers(
        self,
        snapshots: dict[UUID, SessionSnapshot],
        session_ids: tuple[UUID, ...],
    ) -> None:
        """Attach normalized teacher ids and public teacher details to snapshots."""
        rows = self.session.execute(
            select(
                session_teachers.c.session_id,
                Teacher.id,
                Teacher.number,
                Teacher.name,
                Teacher.acronym,
            )
            .join(Teacher, Teacher.id == session_teachers.c.teacher_id)
            .where(session_teachers.c.session_id.in_(session_ids))
            .order_by(session_teachers.c.session_id, Teacher.number, Teacher.id),
        ).all()

        teacher_ids_by_session: dict[UUID, list[str]] = defaultdict(list)
        teachers_by_session: dict[UUID, list[TeacherSnapshot]] = defaultdict(list)
        for row in rows:
            teacher_ids_by_session[row.session_id].append(row.id.hex)
            teachers_by_session[row.session_id].append(
                {"number": row.number, "name": row.name, "acronym": row.acronym},
            )

        for session_id, snapshot in snapshots.items():
            snapshot["teacher_ids"] = tuple(teacher_ids_by_session[session_id])
            snapshot["teachers"] = tuple(teachers_by_session[session_id])

    def _attach_class_subjects(
        self,
        snapshots: dict[UUID, SessionSnapshot],
        session_ids: tuple[UUID, ...],
    ) -> None:
        """Attach class ids, class codes, and subject details to session snapshots."""
        rows = self.session.execute(
            select(
                SessionClassSubject.session_id,
                Class.id.label("class_id"),
                Class.code.label("class_code"),
                Subject.name.label("subject_name"),
                Subject.acronym.label("subject_acronym"),
                Subject.code.label("subject_code"),
            )
            .join(Class, Class.id == SessionClassSubject.class_id)
            .join(Subject, Subject.id == SessionClassSubject.subject_id)
            .where(SessionClassSubject.session_id.in_(session_ids))
            .order_by(
                SessionClassSubject.session_id,
                Class.code,
                Subject.acronym,
                Subject.code,
            ),
        ).all()

        class_ids_by_session: dict[UUID, set[str]] = defaultdict(set)
        classes_by_session: dict[UUID, list[str]] = defaultdict(list)
        subjects_by_session: dict[UUID, list[SubjectSnapshot]] = defaultdict(list)
        seen_classes: dict[UUID, set[str]] = defaultdict(set)
        seen_subjects: dict[UUID, set[tuple[str, str, str]]] = defaultdict(set)

        for row in rows:
            class_ids_by_session[row.session_id].add(row.class_id.hex)

            if row.class_code not in seen_classes[row.session_id]:
                classes_by_session[row.session_id].append(row.class_code)
                seen_classes[row.session_id].add(row.class_code)

            subject_key = (row.subject_name, row.subject_acronym, row.subject_code)
            if subject_key not in seen_subjects[row.session_id]:
                subjects_by_session[row.session_id].append(
                    {
                        "name": row.subject_name,
                        "acronym": row.subject_acronym,
                        "code": row.subject_code,
                    },
                )
                seen_subjects[row.session_id].add(subject_key)

        for session_id, snapshot in snapshots.items():
            snapshot["class_ids"] = tuple(sorted(class_ids_by_session[session_id]))
            snapshot["classes"] = classes_by_session[session_id]
            snapshot["subjects"] = tuple(subjects_by_session[session_id])

    def get_original_block_weeks(
        self,
        original_block_ids: Collection[UUID],
    ) -> dict[UUID, list[date]]:
        """Return every week each given recurring block runs in, keyed by block id."""
        if not original_block_ids:
            return {}

        rows = self.session.execute(
            select(SessionModel.original_block_id, SessionModel.week)
            .where(SessionModel.original_block_id.in_(original_block_ids))
            .order_by(SessionModel.original_block_id, SessionModel.week),
        ).all()

        weeks_by_block: dict[UUID, list[date]] = defaultdict(list)
        for row in rows:
            weeks_by_block[row.original_block_id].append(row.week)
        return dict(weeks_by_block)
