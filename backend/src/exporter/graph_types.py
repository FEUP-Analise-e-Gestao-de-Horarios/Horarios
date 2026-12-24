from dataclasses import dataclass
from datetime import date
from typing import Literal

import networkx as nx

from src.projects.projects_db.schemas.weekday import WeekDay

type Resource = str | int
type ResourceNode = tuple[Resource, int, str, str]
type SessionId = str
type DependencyMap = dict[SessionId, list[SessionId]]
type DependencyConflictMap = dict[SessionId, dict[SessionId, list[str]]]
type ResourceOccupancy = dict[ResourceNode, list[SessionId]]
type DependencyGraph = nx.DiGraph[SessionId]
type CondensedGraph = nx.DiGraph[int]


@dataclass(frozen=True)
class TimePlacement:
    """A session placement in time, independent from rooms/teachers/classes."""

    time_slots: tuple[int, ...]
    weekday: WeekDay | str
    week: date | str

    def node(self, resource: Resource, time_slot: int) -> ResourceNode:
        """Return the graph node for this placement and one resource slot."""
        return (resource, time_slot, str(self.weekday), str(self.week))


@dataclass(frozen=True)
class TimeMovement:
    """Old and new time placement for a changed session."""

    old: TimePlacement
    new: TimePlacement
    changed: bool


@dataclass(frozen=True)
class ResourceMovement:
    """Old and new resources for one resource kind."""

    old: tuple[Resource, ...]
    new: tuple[Resource, ...]


@dataclass(frozen=True)
class ResourceSpec:
    """Configuration for one resource kind."""

    kind: str
    session_field: Literal["room_ids", "teacher_ids", "class_ids"]
    relation_field: str
    id_key: str


RESOURCE_SPECS = (
    ResourceSpec("room", "room_ids", "rooms", "room_id"),
    ResourceSpec("teacher", "teacher_ids", "teachers", "teacher_id"),
    ResourceSpec("class", "class_ids", "class_subjects", "class_id"),
)
