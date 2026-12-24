from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import ColumnElement, FromClause, RowMapping, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session

from src.projects.projects_db.base import Base
from src.projects.projects_db.models.session import Session as SessionModel
from src.projects.projects_db.models.session_class_subject import SessionClassSubject
from src.projects.projects_db.models.subject import Subject
from src.projects.projects_db.schemas.weekday import WeekDay

type ConflictRecord = dict[str, Any]
"""One conflict window being assembled, keyed by the names used in the conflict payload."""


@dataclass(frozen=True)
class ConflictResourceColumn:
    """A selected resource column and the alias used in the conflict payload."""

    alias: str
    column: InstrumentedAttribute[Any]


@dataclass(frozen=True)
class ConflictResourceSpec:
    """Configuration for conflict detection on a resource linked to sessions.

    ``link`` is the table that ties the resource to sessions, and the two link
    columns are its references to the resource and to the session.
    """

    model: type[Base]
    id_column: ConflictResourceColumn
    identifying_columns: Sequence[ConflictResourceColumn]
    link: FromClause | type[Base]
    link_resource_column: ColumnElement[Any] | InstrumentedAttribute[Any]
    link_session_column: ColumnElement[Any] | InstrumentedAttribute[Any]


class ConflictResourceDAO:
    """Shared conflict query for resources connected to scheduled sessions."""

    def __init__(self, session: Session) -> None:
        self.session = session

    @staticmethod
    def to_minutes(hhmm: int) -> int:
        return (hhmm // 100) * 60 + (hhmm % 100)

    @staticmethod
    def _duration_from_minutes(minutes: int) -> int:
        return minutes // 30

    def _cluster_overlaps(
        self,
        rows: Sequence[RowMapping],
        identity_columns: Sequence[ConflictResourceColumn],
    ) -> list[ConflictRecord]:
        buckets: dict[tuple[Any, ...], list[ConflictRecord]] = defaultdict(list)

        for row in rows:
            identity = {column.alias: row[column.alias] for column in identity_columns}
            bucket_key = (
                *(row[column.alias] for column in identity_columns),
                row["week"],
                row["weekday"],
            )
            start_min = self.to_minutes(row["start_time"])
            end_min = start_min + int(row["duration"]) * 30

            buckets[bucket_key].append(
                {
                    "identity": identity,
                    "week": row["week"],
                    "weekday": row["weekday"],
                    "start_time": row["start_time"],
                    "duration": row["duration"],
                    "start_min": start_min,
                    "end_min": end_min,
                    "session_id": row["session_id"],
                },
            )

        conflicts: list[ConflictRecord] = []

        for bucket_rows in buckets.values():
            sorted_rows = sorted(
                bucket_rows,
                key=lambda row: (
                    int(row["start_min"]),
                    int(row["end_min"]),
                    str(row["session_id"]),
                ),
            )

            current_cluster: ConflictRecord | None = None

            for row in sorted_rows:
                if current_cluster is None:
                    current_cluster = {
                        **row["identity"],
                        "week": row["week"],
                        "weekday": row["weekday"],
                        "start_time": row["start_time"],
                        "duration": row["duration"],
                        "start_min": row["start_min"],
                        "end_min": row["end_min"],
                        "session_ids": [row["session_id"]],
                    }
                    continue

                if int(row["start_min"]) < int(current_cluster["end_min"]):
                    current_cluster["end_min"] = max(
                        int(current_cluster["end_min"]),
                        int(row["end_min"]),
                    )
                    current_cluster["duration"] = self._duration_from_minutes(
                        int(current_cluster["end_min"]) - int(current_cluster["start_min"]),
                    )
                    current_cluster["session_ids"].append(row["session_id"])
                    continue

                if len(current_cluster["session_ids"]) > 1:
                    conflicts.append(
                        {
                            key: value
                            for key, value in current_cluster.items()
                            if key not in {"start_min", "end_min"}
                        },
                    )

                current_cluster = {
                    **row["identity"],
                    "week": row["week"],
                    "weekday": row["weekday"],
                    "start_time": row["start_time"],
                    "duration": row["duration"],
                    "start_min": row["start_min"],
                    "end_min": row["end_min"],
                    "session_ids": [row["session_id"]],
                }

            if current_cluster and len(current_cluster["session_ids"]) > 1:
                conflicts.append(
                    {
                        key: value
                        for key, value in current_cluster.items()
                        if key not in {"start_min", "end_min"}
                    },
                )

        return conflicts

    @staticmethod
    def _group_recurring_conflicts(
        conflicts: Sequence[ConflictRecord],
        identity_columns: Sequence[ConflictResourceColumn],
    ) -> list[ConflictRecord]:
        grouped: dict[tuple[Any, ...], ConflictRecord] = {}

        for conflict in conflicts:
            key = (
                *(conflict[column.alias] for column in identity_columns),
                conflict["weekday"],
                conflict["start_time"],
                conflict["duration"],
            )
            existing = grouped.get(key)
            session_ids = list(cast("Sequence[object]", conflict["session_ids"]))

            if existing is None:
                grouped[key] = {
                    **conflict,
                    "weeks": [conflict["week"]],
                    "session_ids": session_ids,
                    "collisions": len(session_ids),
                }
                continue

            cast("list[object]", existing["weeks"]).append(conflict["week"])
            cast("list[object]", existing["session_ids"]).extend(session_ids)
            existing["collisions"] = max(int(existing["collisions"]), len(session_ids))

        result: list[ConflictRecord] = []
        for conflict in grouped.values():
            weeks = sorted(set(cast("Sequence[object]", conflict["weeks"])), key=str)
            session_ids = sorted(
                set(cast("Sequence[object]", conflict["session_ids"])),
                key=str,
            )
            result.append(
                {
                    **conflict,
                    "week": weeks[0],
                    "weeks": weeks,
                    "session_ids": session_ids,
                },
            )

        return sorted(
            result,
            key=lambda conflict: (
                *(str(conflict[column.alias]) for column in identity_columns),
                conflict["week"],
                list(WeekDay).index(conflict["weekday"]),
                int(conflict["start_time"]),
                int(conflict["duration"]),
            ),
        )

    def _add_subject_labels(self, conflicts: list[ConflictRecord]) -> list[ConflictRecord]:
        session_ids = {
            session_id
            for conflict in conflicts
            for session_id in cast("Sequence[object]", conflict["session_ids"])
        }
        if not session_ids:
            return conflicts

        rows = self.session.execute(
            select(
                SessionClassSubject.session_id,
                SessionClassSubject.class_id,
                Subject.acronym,
                Subject.code,
            )
            .join(Subject, Subject.id == SessionClassSubject.subject_id)
            .where(SessionClassSubject.session_id.in_(session_ids)),
        ).all()
        labels_by_session: dict[Any, list[tuple[Any, str]]] = defaultdict(list)
        for row in rows:
            labels_by_session[row.session_id].append(
                (row.class_id, f"{row.acronym} ({row.code})"),
            )

        for conflict in conflicts:
            class_id = conflict.get("class_id")
            labels = {
                label
                for session_id in cast("Sequence[object]", conflict["session_ids"])
                for row_class_id, label in labels_by_session.get(session_id, [])
                if class_id is None or row_class_id == class_id
            }
            conflict["subject_labels"] = sorted(labels)

        return conflicts

    def _get_overlapping_days(
        self,
        spec: ConflictResourceSpec,
    ) -> set[tuple[Any, Any, Any]]:
        """Return the (resource id, week, weekday) combinations that hold an overlap.

        SQLite walks each resource's sessions for a day in start order, keeping
        the latest end time seen so far: a session that starts before it overlaps
        an earlier one. Comparing with the latest end, not just the previous
        session, catches a long session that overlaps several later ones.

        Only the days where that happens are returned, so the rest of the
        timetable never has to be loaded.
        """
        start_min = (SessionModel.start_time // 100) * 60 + SessionModel.start_time % 100
        latest_end = func.max(start_min + SessionModel.duration * 30).over(
            partition_by=(spec.link_resource_column, SessionModel.week, SessionModel.weekday),
            order_by=SessionModel.start_time,
            rows=(None, -1),
        )
        slots = (
            select(
                spec.link_resource_column.label("resource_id"),
                SessionModel.week,
                SessionModel.weekday,
                start_min.label("start_min"),
                latest_end.label("latest_end"),
            )
            .select_from(spec.link)
            .join(SessionModel, SessionModel.id == spec.link_session_column)
            .subquery()
        )
        stmt = (
            select(slots.c.resource_id, slots.c.week, slots.c.weekday)
            .where(slots.c.start_min < slots.c.latest_end)
            .distinct()
        )

        return {
            (row.resource_id, row.week, row.weekday) for row in self.session.execute(stmt).all()
        }

    def get_conflicting_slots(
        self,
        spec: ConflictResourceSpec,
    ) -> list[ConflictRecord]:
        """Return overlapping resource allocations grouped into conflict windows."""
        identity_columns = (spec.id_column, *spec.identifying_columns)

        overlapping_days = self._get_overlapping_days(spec)
        if not overlapping_days:
            return []

        stmt = (
            select(
                *(column.column.label(column.alias) for column in identity_columns),
                SessionModel.id.label("session_id"),
                SessionModel.week,
                SessionModel.weekday,
                SessionModel.start_time,
                SessionModel.duration,
            )
            .select_from(spec.model)
            .join(spec.link, spec.link_resource_column == spec.id_column.column)
            .join(SessionModel, SessionModel.id == spec.link_session_column)
            .where(
                spec.id_column.column.in_({resource_id for resource_id, _, _ in overlapping_days}),
            )
        )
        # The query narrows by resource; keep only the days that hold an overlap.
        rows = [
            row
            for row in self.session.execute(stmt).mappings().all()
            if (row[spec.id_column.alias], row["week"], row["weekday"]) in overlapping_days
        ]

        conflicts = self._cluster_overlaps(rows, identity_columns)
        return self._add_subject_labels(
            self._group_recurring_conflicts(conflicts, identity_columns),
        )
