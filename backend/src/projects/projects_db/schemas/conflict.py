import datetime
from uuid import UUID

from pydantic import BaseModel

from src.projects.projects_db.schemas.weekday import WeekDay


class ResourceConflict(BaseModel):
    """One overlapping window for a resource on a given weekday.

    ``start_time`` and ``duration`` span the whole window, ``session_ids`` lists
    every session in it, and ``weeks`` lists each week it recurs in (``week`` is
    the first of them). The subclasses add the fields identifying the resource.
    """

    week: datetime.date
    weeks: list[datetime.date]
    weekday: WeekDay
    start_time: int
    duration: int

    collisions: int
    session_ids: list[UUID]
    subject_labels: list[str]
