from src.projects.projects_db.base import Base

from .class_ import Class
from .class_red_block import ClassRedBlock
from .degree import Degree
from .export_cache import ExportCache
from .export_checklist_item import ExportChecklistItem
from .export_state import ExportState, register_export_dirty_triggers
from .modified_session import ModifiedSession
from .parallel_block_group_member import ParallelBlockGroupMember
from .parallel_confirmed_candidate import ParallelConfirmedCandidate
from .room import Room
from .room_red_block import RoomRedBlock
from .session import Session
from .session_class_subject import SessionClassSubject
from .subject import Subject
from .teacher import Teacher
from .teacher_red_block import TeacherRedBlock
from .year import Year

__all__ = [
    "Class",
    "ClassRedBlock",
    "Degree",
    "ExportCache",
    "ExportChecklistItem",
    "ExportState",
    "ModifiedSession",
    "ParallelBlockGroupMember",
    "ParallelConfirmedCandidate",
    "Room",
    "RoomRedBlock",
    "Session",
    "SessionClassSubject",
    "Subject",
    "Teacher",
    "TeacherRedBlock",
    "Year",
]

# Every model above must be imported first: the triggers attach to their tables.
register_export_dirty_triggers(Base.metadata)
