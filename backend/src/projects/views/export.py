from collections.abc import Iterable

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views import View

from src.core.decorators import require_auth, require_project
from src.core.schemas import SuccessResponse
from src.core.validation import validate_query_params, validate_request_body
from src.exporter.compact_payload import compact_export_payload, format_export_payload
from src.exporter.export_graph import ExportGraph
from src.exporter.schemas import ProjectExportPayload
from src.projects.projects_db.dao import (
    ClassDAO,
    ExportChecklistDAO,
    RoomDAO,
    SessionDAO,
    TeacherDAO,
)
from src.projects.projects_db.paths import general_db, initial_db
from src.projects.projects_db.registry import get_session as get_project_session
from src.projects.views.schemas.export import (
    ExportChecklistResponse,
    ExportRequest,
    ExportSessionContextQueryParams,
    ExportSessionContextResource,
    ExportSessionContextResponse,
    SetExportChecklistItemRequest,
)
from src.projects.views.schemas.shared import RedBlockBase
from src.projects.views.schemas.week_blocks import WeekBlock


class ProjectExportView(View):
    """API endpoint: compute the diff and conflicts between a project's
    initial and current databases."""

    @require_auth
    @require_project
    def post(self, request: HttpRequest, project_id: int) -> HttpResponse:
        # Every field has a default, so a request without a body is valid.
        validated, err = validate_request_body(ExportRequest, request.body or b"{}")
        if err is not None:
            return err
        assert validated is not None

        with get_project_session(general_db(project_id)) as db_session:
            session_dao = SessionDAO(db_session)

            alias = session_dao.attach_db(initial_db(project_id))
            added_removed_sessions = session_dao.get_added_removed_records(alias)
            rooms_conflicts = RoomDAO(db_session).get_conflicting_slots()
            teacher_conflicts = TeacherDAO(db_session).get_conflicting_slots()
            classes_conflicts = ClassDAO(db_session).get_conflicting_slots()

            modifications = session_dao.get_changes_only(alias)
            modification_steps = ExportGraph(modifications, project_id).build_modification_steps()

            session_dao.detach_db(alias)

            data = ProjectExportPayload.model_validate(
                {
                    "added_removed_sessions": added_removed_sessions,
                    "rooms_conflicts": rooms_conflicts,
                    "teacher_conflicts": teacher_conflicts,
                    "classes_conflicts": classes_conflicts,
                    "modification_steps": modification_steps,
                    "checked_item_keys": ExportChecklistDAO(db_session).get_checked_item_keys(),
                },
            )

            return JsonResponse(
                SuccessResponse(
                    message="Project export computed successfully",
                    data=format_export_payload(
                        compact_export_payload(data),
                        validated.payload_format,
                    ),
                ).model_dump(),
            )


class ProjectExportChecklistView(View):
    """API endpoint: persist checked exporter work items."""

    @require_auth
    @require_project
    def patch(self, request: HttpRequest, project_id: int) -> HttpResponse:
        validated, err = validate_request_body(SetExportChecklistItemRequest, request.body)
        if err is not None:
            return err
        assert validated is not None

        with get_project_session(general_db(project_id)) as db_session:
            checked_item_keys = ExportChecklistDAO(db_session).set_checked(
                validated.item_key,
                validated.checked,
            )
            db_session.commit()

            return JsonResponse(
                SuccessResponse(
                    message="Export checklist updated successfully",
                    data=ExportChecklistResponse(checked_item_keys=checked_item_keys),
                ).model_dump(),
            )

    @require_auth
    @require_project
    def delete(self, request: HttpRequest, project_id: int) -> HttpResponse:
        with get_project_session(general_db(project_id)) as db_session:
            checked_item_keys = ExportChecklistDAO(db_session).clear_checked_items()
            db_session.commit()

            return JsonResponse(
                SuccessResponse(
                    message="Export checklist cleared successfully",
                    data=ExportChecklistResponse(checked_item_keys=checked_item_keys),
                ).model_dump(),
            )


class ProjectExportSessionContextView(View):
    """API endpoint: fetch dashboard context for an added or removed export session."""

    @require_auth
    @require_project
    def get(self, request: HttpRequest, project_id: int) -> HttpResponse:
        params, err = validate_query_params(ExportSessionContextQueryParams, request.GET)
        if err is not None:
            return err
        assert params is not None

        # A removed session no longer exists in the current timetable.
        db_path = initial_db(project_id) if params.change == "removed" else general_db(project_id)

        with get_project_session(db_path) as db_session:
            session_dao = SessionDAO(db_session)
            includes = list(SessionDAO.Include)

            classes: list[ExportSessionContextResource] = []
            class_dao = ClassDAO(db_session)
            for class_id in params.class_ids:
                class_ = class_dao.get(class_id)
                if class_ is None:
                    continue
                year = class_.year
                classes.append(
                    ExportSessionContextResource(
                        id=class_.id,
                        kind="class",
                        title=class_.code,
                        subtitle=_join_parts(
                            [year.degree.name, f"{year.number}º ano"] if year else [],
                        ),
                        blocks=WeekBlock.from_sessions(
                            session_dao.get_by_class(class_id, includes=includes),
                        ),
                        red_blocks=_red_blocks(class_.red_blocks),
                    ),
                )

            rooms: list[ExportSessionContextResource] = []
            room_dao = RoomDAO(db_session)
            for room_id in params.room_ids:
                room = room_dao.get(room_id)
                if room is None:
                    continue
                rooms.append(
                    ExportSessionContextResource(
                        id=room.id,
                        kind="room",
                        title=room.name,
                        subtitle=_join_parts(
                            [room.type, room.size, f"{room.seats} lugares" if room.seats else None],
                        ),
                        blocks=WeekBlock.from_sessions(
                            session_dao.get_by_room(room_id, includes=includes),
                        ),
                        red_blocks=_red_blocks(room.red_blocks),
                    ),
                )

            teachers: list[ExportSessionContextResource] = []
            teacher_dao = TeacherDAO(db_session)
            for teacher_id in params.teacher_ids:
                teacher = teacher_dao.get(teacher_id)
                if teacher is None:
                    continue
                teachers.append(
                    ExportSessionContextResource(
                        id=teacher.id,
                        kind="teacher",
                        title=teacher.acronym or teacher.name,
                        subtitle=teacher.name,
                        blocks=WeekBlock.from_sessions(
                            session_dao.get_by_teacher(teacher_id, includes=includes),
                        ),
                        red_blocks=_red_blocks(teacher.red_blocks),
                    ),
                )

            return JsonResponse(
                SuccessResponse(
                    message="Export session context retrieved successfully",
                    data=ExportSessionContextResponse(
                        classes=classes,
                        rooms=rooms,
                        teachers=teachers,
                    ),
                ).model_dump(),
            )


def _join_parts(parts: Iterable[str | None]) -> str:
    return " · ".join(part for part in parts if part)


def _red_blocks(rows: Iterable[object]) -> list[RedBlockBase]:
    return [RedBlockBase.model_validate(row) for row in rows]
