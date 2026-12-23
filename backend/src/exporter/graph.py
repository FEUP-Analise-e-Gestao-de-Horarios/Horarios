import heapq
import itertools
import json
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any, Literal, Self, TypeGuard, TypeIs, cast
from uuid import UUID

import networkx as nx
from sqlalchemy.orm import Session as DBSession

from src.exporter.graph_types import (
    RESOURCE_SPECS,
    CondensedGraph,
    DependencyConflictMap,
    DependencyGraph,
    DependencyMap,
    Resource,
    ResourceMovement,
    ResourceNode,
    ResourceOccupancy,
    ResourceSpec,
    SessionId,
    TimeMovement,
    TimePlacement,
)
from src.exporter.graph_utils import get_time_slots, parse_week_date
from src.exporter.schemas import ExportModificationStep, ExportSessionSnapshot
from src.projects.projects_db.dao.database_diff_dao import (
    AddedRemovedRecords,
    ChangedRecords,
    ColumnChange,
    RecordChanges,
)
from src.projects.projects_db.dao.export_snapshot_dao import ExportSnapshotDAO, SessionSnapshot
from src.projects.projects_db.schemas.weekday import WeekDay

type FieldChange = ColumnChange | AddedRemovedRecords | None
"""How one field of a session changed, or ``None`` if it did not."""

TIME_FIELDS = ("start_time", "weekday", "week", "duration")
GRAPH_ONLY_FIELDS = ("room_ids", "teacher_ids", "class_ids")


class ExportGraph:
    """Build dependency-aware export steps for modified timetable sessions."""

    def __init__(
        self,
        changes: ChangedRecords,
        current_sessions: dict[SessionId, SessionSnapshot],
        initial_sessions: dict[SessionId, SessionSnapshot],
        original_block_weeks: dict[UUID, list[date]],
    ):
        """Store the changed sessions as they are now and as they were initially.

        Args:
            changes: Field-level changes keyed by session id.
            current_sessions: Current snapshot of each changed session, keyed by session id.
            initial_sessions: Initial snapshot of each changed session, keyed by session id.
            original_block_weeks: Every week each recurring block of those sessions runs in.
        """
        self.changes = cast(dict[SessionId, RecordChanges], changes)
        self.current_sessions = current_sessions
        self.initial_sessions = initial_sessions
        self.original_block_weeks = original_block_weeks
        self.dependency_graph: DependencyGraph | None = None

    @classmethod
    def from_databases(
        cls,
        changes: ChangedRecords,
        current_session: DBSession,
        initial_session: DBSession,
    ) -> Self:
        """Load the changed sessions as they are now and as they were initially.

        Args:
            changes: Field-level changes keyed by session id.
            current_session: Session on the project's current (general) database.
            initial_session: Session on the project's initial database.
        """
        session_ids = [UUID(hex=str(session_id)) for session_id in changes]
        current_sessions = ExportSnapshotDAO(current_session).get_session_snapshots(session_ids)
        initial_dao = ExportSnapshotDAO(initial_session)
        initial_sessions = initial_dao.get_session_snapshots(session_ids)

        return cls(
            changes,
            {session_id.hex: snapshot for session_id, snapshot in current_sessions.items()},
            {session_id.hex: snapshot for session_id, snapshot in initial_sessions.items()},
            initial_dao.get_original_block_weeks(
                {snapshot["original_block_id"] for snapshot in initial_sessions.values()},
            ),
        )

    # -------------------------------------------------------------------
    # -- Reading the changes
    # -------------------------------------------------------------------

    @staticmethod
    def is_column_change(change: FieldChange) -> TypeIs[ColumnChange]:
        """Check whether a diff entry contains an ``old`` and ``new`` value."""
        return isinstance(change, dict) and "old" in change and "new" in change

    @staticmethod
    def is_relation_change(change: FieldChange) -> TypeGuard[AddedRemovedRecords]:
        """Check whether a diff entry contains added or removed relation rows."""
        return isinstance(change, dict) and (
            bool(change.get("added")) or bool(change.get("removed"))
        )

    @classmethod
    def get_relation_ids(
        cls,
        change: FieldChange,
        change_type: Literal["added", "removed"],
        id_key: str,
    ) -> set[str]:
        """Extract relation ids from an added/removed diff bucket."""
        if not cls.is_relation_change(change):
            return set()

        return {row[id_key] for row in change.get(change_type, []) if id_key in row}

    def get_old_resources(
        self,
        current_resources: tuple[Resource, ...],
        change: FieldChange,
        id_key: str,
    ) -> tuple[Resource, ...]:
        """Reconstruct old resources from current resources and relation diffs."""
        current = set(current_resources)
        added = self.get_relation_ids(change, "added", id_key)
        removed = self.get_relation_ids(change, "removed", id_key)

        return tuple(sorted((current - added) | removed))

    @classmethod
    def get_old_value(cls, changes: RecordChanges, field: str, current: Any) -> Any:
        """Return a column's value before the change, or ``current`` if it did not change."""
        change = changes.get(field)
        return change["old"] if cls.is_column_change(change) else current

    def build_current_placement(self, session_data: SessionSnapshot) -> TimePlacement:
        """Build the current time placement for a session snapshot."""
        return TimePlacement(
            time_slots=get_time_slots(session_data["start_time"], session_data["duration"]),
            weekday=WeekDay(session_data["weekday"]),
            week=session_data["week"],
        )

    def build_time_movement(
        self,
        session_data: SessionSnapshot,
        changes: RecordChanges,
    ) -> TimeMovement:
        """Build old/new time placement for a changed session."""
        return TimeMovement(
            old=TimePlacement(
                time_slots=get_time_slots(
                    self.get_old_value(changes, "start_time", session_data["start_time"]),
                    self.get_old_value(changes, "duration", session_data["duration"]),
                ),
                weekday=WeekDay(self.get_old_value(changes, "weekday", session_data["weekday"])),
                week=self.get_old_value(changes, "week", session_data["week"]),
            ),
            new=self.build_current_placement(session_data),
            changed=any(self.is_column_change(changes.get(field)) for field in TIME_FIELDS),
        )

    def build_resource_movement(
        self,
        session_data: SessionSnapshot,
        changes: RecordChanges,
        spec: ResourceSpec,
    ) -> ResourceMovement:
        """Build old/new resource sets for one resource kind."""
        current_resources = session_data[spec.session_field]

        return ResourceMovement(
            old=self.get_old_resources(
                current_resources,
                changes.get(spec.relation_field),
                spec.id_key,
            ),
            new=current_resources,
        )

    # -------------------------------------------------------------------
    # -- Dependency graph
    # -------------------------------------------------------------------

    def get_current_occupancy(self) -> dict[str, ResourceOccupancy]:
        """Return the changed sessions occupying each resource slot in the current timetable.

        Only another changed session can block a change, so the snapshots already
        loaded for the changed sessions are all the occupancy the dependencies need.
        """
        occupancy: dict[str, ResourceOccupancy] = {
            spec.kind: defaultdict(list) for spec in RESOURCE_SPECS
        }

        for session_id in self.changes:
            session_data = self.current_sessions.get(session_id)
            if session_data is None:
                continue

            placement = self.build_current_placement(session_data)
            for spec in RESOURCE_SPECS:
                for resource in session_data[spec.session_field]:
                    for time_slot in placement.time_slots:
                        node = placement.node(resource, time_slot)
                        occupancy[spec.kind][node].append(session_id)

        return occupancy

    @staticmethod
    def get_vacated_nodes(resources: ResourceMovement, time: TimeMovement) -> set[ResourceNode]:
        """Return the old resource slots a session leaves for one resource kind.

        A session that changed week, weekday, or time leaves its old slots for
        every old resource. A session that only changed resources leaves the
        slots of the resources it no longer uses.
        """
        if not time.changed and not resources.changed:
            return set()

        return {
            time.old.node(old_resource, old_time_slot)
            for old_resource, _new_resource in resources.pairs(time.changed)
            for old_time_slot in time.old.time_slots
        }

    def build_change_dependency_graph(self) -> DependencyGraph:
        """Build a graph where each node is a changed session.

        Edge direction is ``vacating_change -> occupying_change``: if session B
        ends up in a slot that changed session A vacates, B depends on A moving
        first. Cycles therefore represent exchanges.
        """
        dependency_graph: DependencyGraph = nx.DiGraph()
        dependency_graph.add_nodes_from(self.changes)

        occupancy = self.get_current_occupancy()
        for session_id, changes in self.changes.items():
            session_data = self.current_sessions.get(session_id)
            if session_data is None:
                continue

            time = self.build_time_movement(session_data, changes)
            for spec in RESOURCE_SPECS:
                resources = self.build_resource_movement(session_data, changes, spec)
                for node in self.get_vacated_nodes(resources, time):
                    for occupant_id in occupancy[spec.kind].get(node, ()):
                        if occupant_id == session_id:
                            continue

                        if not dependency_graph.has_edge(session_id, occupant_id):
                            dependency_graph.add_edge(session_id, occupant_id, conflict_kinds=set())
                        dependency_graph.edges[session_id, occupant_id]["conflict_kinds"].add(
                            spec.kind,
                        )

        return dependency_graph

    def get_dependency_graph(self) -> DependencyGraph:
        """Return the change dependency graph, building it on first use."""
        if self.dependency_graph is None:
            self.dependency_graph = self.build_change_dependency_graph()

        return self.dependency_graph

    def get_dependencies(self) -> DependencyMap:
        """Return the direct prerequisite changes of every changed session."""
        dependency_graph = self.get_dependency_graph()
        return {
            node: sorted(dependency_graph.predecessors(node)) for node in dependency_graph.nodes
        }

    def get_dependency_conflicts(self) -> DependencyConflictMap:
        """Return the resource kinds behind each direct prerequisite of every change."""
        dependency_graph = self.get_dependency_graph()
        return {
            node: {
                dependency: sorted(dependency_graph.edges[dependency, node]["conflict_kinds"])
                for dependency in dependency_graph.predecessors(node)
            }
            for node in dependency_graph.nodes
        }

    # -------------------------------------------------------------------
    # -- Ordering
    # -------------------------------------------------------------------

    def get_session_classes(self, session_id: SessionId) -> tuple[str, ...]:
        """Return sorted class codes for a session id."""
        session_data = self.current_sessions.get(session_id)
        return tuple(sorted(session_data["classes"])) if session_data else ()

    def get_group_classes(self, group: set[SessionId] | list[SessionId]) -> tuple[str, ...]:
        """Return sorted class codes touched by a group of session ids."""
        classes: set[str] = set()

        for session_id in group:
            classes.update(self.get_session_classes(session_id))

        return tuple(sorted(classes))

    def sort_group_by_classes(self, group: set[SessionId]) -> list[SessionId]:
        """Sort sessions inside one dependency group by class, then by id."""
        return sorted(
            group,
            key=lambda session_id: (self.get_session_classes(session_id), session_id),
        )

    def topological_sort_by_classes(self, condensed_graph: CondensedGraph) -> list[int]:
        """Topologically sort dependency groups while keeping classes clustered.

        At each step this chooses from the currently dependency-safe groups.
        The preferred group is the one sharing the most classes with the group
        emitted immediately before it.
        """
        in_degrees = dict(condensed_graph.in_degree())
        ready: dict[tuple[str, ...], list[tuple[tuple[str, ...], int]]] = {}
        ordered: list[int] = []
        previous_classes: set[str] = set()

        def add_ready(component: int) -> None:
            """Queue a dependency-safe group under its classes, ordered by session ids."""
            members: set[SessionId] = condensed_graph.nodes[component]["members"]
            heapq.heappush(
                ready.setdefault(self.get_group_classes(members), []),
                (tuple(sorted(members)), component),
            )

        def priority_key(classes: tuple[str, ...]) -> tuple[int, tuple[str, ...]]:
            """Prefer class continuity, then a stable order by class codes."""
            return (-len(previous_classes.intersection(classes)), classes)

        for component, degree in in_degrees.items():
            if degree == 0:
                add_ready(component)

        while ready:
            classes = min(ready, key=priority_key)
            _session_ids, component = heapq.heappop(ready[classes])
            if not ready[classes]:
                del ready[classes]

            ordered.append(component)
            previous_classes = set(classes)

            for successor in condensed_graph.successors(component):
                in_degrees[successor] -= 1
                if in_degrees[successor] == 0:
                    add_ready(successor)

        return ordered

    def order_change_groups_using_graph(
        self,
    ) -> list[list[SessionId]]:
        """Return changed sessions in dependency order, grouped by exchanges.

        Strongly connected components are returned as one group because their
        sessions mutually depend on each other. Independent groups are sorted
        topologically and then class-aware to reduce timetable context switches.
        """
        dependency_graph = self.get_dependency_graph()
        components = list(nx.strongly_connected_components(dependency_graph))
        condensed_graph: CondensedGraph = nx.condensation(dependency_graph, components)

        return [
            self.sort_group_by_classes(condensed_graph.nodes[component]["members"])
            for component in self.topological_sort_by_classes(condensed_graph)
        ]

    def is_exact_time_exchange(self, dependency_group: list[SessionId]) -> bool:
        """Return whether a dependency cycle is an exact time-slot exchange."""
        if len(dependency_group) < 2:
            return False

        old_placements: list[tuple[tuple[int, ...], str, str]] = []
        new_placements: list[tuple[tuple[int, ...], str, str]] = []

        for session_id in dependency_group:
            session_data = self.current_sessions.get(session_id)
            if session_data is None:
                return False

            movement = self.build_time_movement(session_data, self.changes[session_id])
            old_placements.append(self.time_placement_key(movement.old))
            new_placements.append(self.time_placement_key(movement.new))

        return sorted(old_placements) == sorted(new_placements)

    @staticmethod
    def time_placement_key(placement: TimePlacement) -> tuple[tuple[int, ...], str, str]:
        """Return a comparable key for one session's occupied time slots."""
        return (placement.time_slots, str(placement.weekday), str(placement.week))

    def get_graph_ordered_modifications(self) -> list[tuple[SessionId, str]]:
        """Return changed sessions in graph order with their export step type."""
        ordered_modifications: list[tuple[SessionId, str]] = []
        for dependency_group in self.order_change_groups_using_graph():
            step_type = "exchange" if self.is_exact_time_exchange(dependency_group) else "move"
            ordered_modifications.extend((session_id, step_type) for session_id in dependency_group)

        return ordered_modifications

    # -------------------------------------------------------------------
    # -- Steps
    # -------------------------------------------------------------------

    def build_modification_steps(self) -> list[ExportModificationStep]:
        """Return export-ready modification steps with dependencies and session data."""
        dependencies = self.get_dependencies()
        dependency_conflicts = self.get_dependency_conflicts()
        session_ids_by_group: dict[tuple[UUID, str], list[SessionId]] = defaultdict(list)
        exchange_groups: set[tuple[UUID, str]] = set()

        for session_id, step_type in self.get_graph_ordered_modifications():
            key = self.get_session_group_key(session_id)
            session_ids_by_group[key].append(session_id)
            if step_type == "exchange":
                exchange_groups.add(key)

        return [
            ExportModificationStep.model_validate(
                self.build_modification_step(
                    session_ids,
                    "exchange" if key in exchange_groups else "move",
                    dependencies,
                    dependency_conflicts,
                ),
            )
            for key, session_ids in session_ids_by_group.items()
        ]

    def get_session_group_key(self, session_id: SessionId) -> tuple[UUID, str]:
        """Return the recurring-block key used to group export changes."""
        block_id = self.initial_sessions[session_id]["original_block_id"]
        changes = self.groupable_changes(self.changes[session_id])
        changes_key = json.dumps(changes, sort_keys=True, default=str)
        return (block_id, changes_key)

    def build_modification_step(
        self,
        session_ids: list[SessionId],
        step_type: str,
        dependencies: DependencyMap,
        dependency_conflicts: DependencyConflictMap,
    ) -> dict[str, Any]:
        """Build one export step from already grouped changed sessions."""
        return {
            "type": step_type,
            **self.build_session_group(session_ids, dependencies, dependency_conflicts),
        }

    def build_session_group(
        self,
        session_ids: list[SessionId],
        dependencies: DependencyMap,
        dependency_conflicts: DependencyConflictMap,
    ) -> dict[str, Any]:
        """Return one frontend-ready recurring-block modification group."""
        sorted_session_ids = self.sort_session_ids_by_week(session_ids)
        representative_id = sorted_session_ids[0]
        weeks = [
            str(self.initial_sessions[session_id]["week"]) for session_id in sorted_session_ids
        ]
        original_block_id = self.initial_sessions[representative_id]["original_block_id"]
        all_block_weeks = self.original_block_weeks[original_block_id]

        return {
            "original_block_id": original_block_id,
            "session_ids": sorted_session_ids,
            "weeks": weeks,
            "week_range": self.build_week_range(weeks),
            "applies_to_all_weeks": set(map(str, weeks)) == set(map(str, all_block_weeks)),
            "modifications": self.build_group_modifications(sorted_session_ids),
            "dependencies": sorted(
                {
                    dependency
                    for session_id in sorted_session_ids
                    for dependency in dependencies[session_id]
                    if dependency not in sorted_session_ids
                },
            ),
            "dependency_conflicts": self.build_dependency_conflicts(
                sorted_session_ids,
                dependency_conflicts,
            ),
            "session": self.get_public_session_data(representative_id),
        }

    @staticmethod
    def build_dependency_conflicts(
        session_ids: list[SessionId],
        dependency_conflicts: DependencyConflictMap,
    ) -> dict[str, list[str]]:
        """Return the resource kinds behind each prerequisite outside the given group."""
        return {
            dependency: kinds
            for session_id in session_ids
            for dependency, kinds in dependency_conflicts.get(session_id, {}).items()
            if dependency not in session_ids
        }

    def sort_session_ids_by_week(self, session_ids: list[SessionId]) -> list[SessionId]:
        """Sort session ids by their public week and then by id."""
        return sorted(
            session_ids,
            key=lambda session_id: (str(self.initial_sessions[session_id]["week"]), session_id),
        )

    def build_group_modifications(self, session_ids: list[SessionId]) -> RecordChanges:
        """Return modifications shared by a displayed recurring-block group."""
        if len(session_ids) <= 1:
            return self.changes[session_ids[0]]

        # The individual sessions in a recurring block necessarily differ by
        # week. The frontend displays that as a grouped week range, so keeping a
        # representative week row here would make the block look split again.
        return self.groupable_changes(self.changes[session_ids[0]])

    @staticmethod
    def groupable_changes(changes: RecordChanges) -> RecordChanges:
        """Return changes that can be compared/rendered across recurring weeks."""
        return {field: change for field, change in changes.items() if field != "week"}

    @staticmethod
    def build_week_range(weeks: Sequence[date | str]) -> dict[str, str | bool | None]:
        """Return whether a sorted list of weeks can be displayed as a range."""
        unique_weeks = sorted(
            {parsed_week for week in weeks if (parsed_week := parse_week_date(week)) is not None},
        )
        if not unique_weeks:
            return {"start": None, "end": None, "contiguous": False}

        contiguous = all(
            current - previous == timedelta(days=7)
            for previous, current in itertools.pairwise(unique_weeks)
        )

        return {
            "start": unique_weeks[0].isoformat(),
            "end": unique_weeks[-1].isoformat(),
            "contiguous": contiguous,
        }

    def get_public_session_data(self, session_id: SessionId) -> ExportSessionSnapshot:
        """Return session data without graph-only resource id fields."""
        return ExportSessionSnapshot.model_validate(
            {
                field: value
                for field, value in self.initial_sessions[session_id].items()
                if field not in GRAPH_ONLY_FIELDS
            },
        )
