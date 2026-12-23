"""Unit tests for :class:`src.exporter.export_graph.ExportGraph` pure logic.

These exercise the graph algorithm without a database by constructing an
``ExportGraph`` via ``__new__`` and setting only the attributes each method
reads (the same technique ``tests/integration/test_exporter_app.py`` uses). The
end-to-end pipeline against a real seeded database is covered separately in
``tests/integration/test_export_graph_pipeline.py``.
"""

import datetime

import networkx as nx
from pytest import mark

from src.exporter.export_graph import ExportGraph
from src.exporter.export_graph_types import (
    ResourceMovement,
    ResourceSpec,
    TimeMovement,
    TimePlacement,
)
from src.projects.projects_db.schemas.weekday import WeekDay


def make_graph(**attrs: object) -> ExportGraph:
    """Build an uninitialized ``ExportGraph`` with the given attributes set."""
    graph = ExportGraph.__new__(ExportGraph)
    graph.dependency_graph = None
    for name, value in attrs.items():
        setattr(graph, name, value)
    return graph


ROOM_SPEC = ResourceSpec("room", "room_ids", "rooms", "room_id")


def build_steps(graph: ExportGraph) -> list[dict]:
    """Build the modification steps and dump them as the JSON the API returns."""
    return [step.model_dump(mode="json") for step in graph.build_modification_steps()]


# ---------------------------------------------------------------------------
# -- Change-shape predicates
# ---------------------------------------------------------------------------


@mark.parametrize(
    ("change", "expected"),
    [
        ({"old": 1, "new": 2}, True),
        ({"old": None, "new": 2}, True),
        ({"old": 1}, False),
        ({"new": 2}, False),
        ({"added": [], "removed": []}, False),
        (None, False),
        ("not-a-dict", False),
    ],
)
def test_is_column_change(change: object, expected: bool) -> None:
    assert ExportGraph.is_column_change(change) is expected  # type: ignore[arg-type]


@mark.parametrize(
    ("change", "expected"),
    [
        ({"added": [{"room_id": "r"}], "removed": []}, True),
        ({"added": [], "removed": [{"room_id": "r"}]}, True),
        ({"added": [], "removed": []}, False),
        ({"old": 1, "new": 2}, False),
        (None, False),
        ("x", False),
    ],
)
def test_is_relation_change(change: object, expected: bool) -> None:
    assert ExportGraph.is_relation_change(change) is expected  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# -- get_relation_ids
# ---------------------------------------------------------------------------


def test_get_relation_ids_normalizes_and_skips_rows_without_key() -> None:
    change = {
        "added": [
            {"room_id": "aa-bb"},
            {"room_id": "cc"},
            {"teacher_id": "no-room-key"},
        ],
    }
    assert ExportGraph.get_relation_ids(change, "added", "room_id") == {"aabb", "cc"}


def test_get_relation_ids_returns_empty_for_missing_bucket() -> None:
    assert ExportGraph.get_relation_ids({"removed": []}, "added", "room_id") == set()
    assert ExportGraph.get_relation_ids(None, "added", "room_id") == set()


# ---------------------------------------------------------------------------
# -- get_old_resources
# ---------------------------------------------------------------------------


def test_get_old_resources_without_relation_change_returns_sorted_current() -> None:
    graph = make_graph()
    assert graph.get_old_resources(("b", "a"), None, "room_id") == ("a", "b")


def test_get_old_resources_reconstructs_from_added_and_removed() -> None:
    graph = make_graph()
    # current = {a, b}; a was added and c was removed, so old = {b, c}.
    change = {"added": [{"room_id": "a"}], "removed": [{"room_id": "c"}]}
    assert graph.get_old_resources(("a", "b"), change, "room_id") == ("b", "c")


def test_get_old_resources_normalizes_hyphenated_ids() -> None:
    graph = make_graph()
    change = {"added": [{"room_id": "a-a"}], "removed": []}
    # current {aa, b}; aa was added -> old = {b}.
    assert graph.get_old_resources(("aa", "b"), change, "room_id") == ("b",)


# ---------------------------------------------------------------------------
# -- build_current_placement / build_time_movement
# ---------------------------------------------------------------------------


def test_build_current_placement_expands_slots() -> None:
    graph = make_graph()
    placement = graph.build_current_placement(
        {"start_time": 1000, "duration": 2, "weekday": "monday", "week": "2026-01-05"},
    )
    assert placement == TimePlacement(
        time_slots=(600, 630),
        weekday="monday",
        week="2026-01-05",
    )


def test_build_time_movement_uses_old_column_values_when_changed() -> None:
    graph = make_graph()
    session_data = {
        "start_time": 1000,
        "duration": 2,
        "weekday": "monday",
        "week": "2026-01-05",
    }
    changes = {"start_time": {"old": 830, "new": 1000}}

    movement = graph.build_time_movement(session_data, changes)

    assert movement.old.time_slots == (510, 540)
    assert movement.new.time_slots == (600, 630)
    assert movement.changed is True


def test_build_time_movement_falls_back_to_current_values_when_unchanged() -> None:
    graph = make_graph()
    session_data = {
        "start_time": 1000,
        "duration": 2,
        "weekday": "monday",
        "week": "2026-01-05",
    }
    # Only a room relation changed: the time did not move.
    changes = {"rooms": {"added": [{"room_id": "r"}], "removed": []}}

    movement = graph.build_time_movement(session_data, changes)

    assert movement.old.time_slots == (600, 630)
    assert movement.new.time_slots == (600, 630)
    assert movement.changed is False


def test_build_time_movement_tracks_week_and_weekday_moves() -> None:
    graph = make_graph()
    session_data = {
        "start_time": 830,
        "duration": 2,
        "weekday": "tuesday",
        "week": "2026-01-12",
    }
    changes = {
        "weekday": {"old": "monday", "new": "tuesday"},
        "week": {"old": "2026-01-05", "new": "2026-01-12"},
    }

    movement = graph.build_time_movement(session_data, changes)

    assert movement.old.weekday == "monday"
    assert movement.old.week == "2026-01-05"
    assert movement.new.weekday == "tuesday"
    assert movement.new.week == "2026-01-12"
    assert movement.changed is True


def test_build_time_movement_reads_weekday_as_stored_in_the_database() -> None:
    # The diff reports the stored name, the loaded snapshot carries the enum.
    graph = make_graph()
    session_data = {
        "start_time": 830,
        "duration": 1,
        "weekday": WeekDay.TUESDAY,
        "week": "2026-01-05",
    }
    changes = {"weekday": {"old": "MONDAY", "new": "TUESDAY"}}

    movement = graph.build_time_movement(session_data, changes)

    assert movement.old.node("r1", 510) == ("r1", 510, "monday", "2026-01-05")
    assert movement.new.node("r1", 510) == ("r1", 510, "tuesday", "2026-01-05")


# ---------------------------------------------------------------------------
# -- build_resource_movement
# ---------------------------------------------------------------------------


def test_build_resource_movement_reads_current_and_reconstructs_old() -> None:
    graph = make_graph()
    session_data = {"room_ids": ("a", "b")}
    changes = {"rooms": {"added": [{"room_id": "a"}], "removed": [{"room_id": "c"}]}}

    movement = graph.build_resource_movement(session_data, changes, ROOM_SPEC)

    assert movement.new == ("a", "b")
    assert movement.old == ("b", "c")
    assert movement.changed is True


def test_build_resource_movement_unchanged_when_no_relation_diff() -> None:
    graph = make_graph()
    session_data = {"room_ids": ("a", "b")}

    movement = graph.build_resource_movement(session_data, {}, ROOM_SPEC)

    assert movement.new == ("a", "b")
    assert movement.old == ("a", "b")
    assert movement.changed is False


# ---------------------------------------------------------------------------
# -- get_vacated_nodes
# ---------------------------------------------------------------------------


def _time_movement(old_slot: int, new_slot: int) -> TimeMovement:
    return TimeMovement(
        old=TimePlacement(time_slots=(old_slot,), weekday="monday", week="w"),
        new=TimePlacement(time_slots=(new_slot,), weekday="monday", week="w"),
        changed=old_slot != new_slot,
    )


def test_get_vacated_nodes_returns_old_slots_when_time_changed() -> None:
    resources = ResourceMovement(old=("r1",), new=("r1",))

    nodes = ExportGraph.get_vacated_nodes(resources, _time_movement(510, 600))

    assert nodes == {("r1", 510, "monday", "w")}


def test_get_vacated_nodes_returns_dropped_resource_when_only_resources_changed() -> None:
    resources = ResourceMovement(old=("r1",), new=("r2",))

    nodes = ExportGraph.get_vacated_nodes(resources, _time_movement(510, 510))

    assert nodes == {("r1", 510, "monday", "w")}


def test_get_vacated_nodes_includes_tail_of_a_session_that_got_shorter() -> None:
    resources = ResourceMovement(old=("r1",), new=("r1",))
    time = TimeMovement(
        old=TimePlacement(time_slots=(510, 540, 570, 600), weekday="monday", week="w"),
        new=TimePlacement(time_slots=(510, 540), weekday="monday", week="w"),
        changed=True,
    )

    nodes = ExportGraph.get_vacated_nodes(resources, time)

    assert nodes == {("r1", slot, "monday", "w") for slot in (510, 540, 570, 600)}


def test_get_vacated_nodes_empty_when_nothing_changed() -> None:
    resources = ResourceMovement(old=("r1",), new=("r1",))

    assert ExportGraph.get_vacated_nodes(resources, _time_movement(510, 510)) == set()


# ---------------------------------------------------------------------------
# -- build_change_dependency_graph
# ---------------------------------------------------------------------------


def _room_session(session_id: str, start_time: int, duration: int = 1) -> dict:
    """Current snapshot of a session in room ``r1`` with no teachers or classes."""
    return {
        "id": session_id,
        "start_time": start_time,
        "duration": duration,
        "weekday": "monday",
        "week": "w",
        "room_ids": ("r1",),
        "teacher_ids": (),
        "class_ids": (),
    }


def test_build_change_dependency_graph_links_mover_to_slot_occupant() -> None:
    # A leaves 08:30 and B moves into it.
    graph = make_graph(
        changes={
            "A": {"start_time": {"old": 830, "new": 1000}},
            "B": {"start_time": {"old": 1130, "new": 830}},
        },
        sessions_by_change_key={"A": _room_session("A", 1000), "B": _room_session("B", 830)},
    )

    dependency_graph = graph.build_change_dependency_graph()

    assert set(dependency_graph.nodes) == {"A", "B"}
    assert list(dependency_graph.edges) == [("A", "B")]
    assert dependency_graph.edges["A", "B"]["conflict_kinds"] == {"room"}


def test_build_change_dependency_graph_ignores_self_dependency() -> None:
    # A moves half an hour later, so it still occupies part of its old slot:
    # no self-edge should be created.
    graph = make_graph(
        changes={"A": {"start_time": {"old": 830, "new": 900}}},
        sessions_by_change_key={"A": _room_session("A", 900, duration=2)},
    )

    dependency_graph = graph.build_change_dependency_graph()

    assert list(dependency_graph.edges) == []


def test_build_change_dependency_graph_skips_changes_without_snapshot() -> None:
    # "X" is in the change set but has no current snapshot, so it cannot block A.
    graph = make_graph(
        changes={
            "A": {"start_time": {"old": 830, "new": 1000}},
            "X": {"start_time": {"old": 1130, "new": 830}},
        },
        sessions_by_change_key={"A": _room_session("A", 1000)},
    )

    dependency_graph = graph.build_change_dependency_graph()

    assert list(dependency_graph.edges) == []
    assert set(dependency_graph.nodes) == {"A", "X"}


# ---------------------------------------------------------------------------
# -- get_dependencies
# ---------------------------------------------------------------------------


def _chain_graph() -> nx.DiGraph:
    graph = nx.DiGraph()
    graph.add_edges_from([("A", "B"), ("B", "C")])
    return graph


def test_get_dependencies_direct_predecessors_only() -> None:
    graph = make_graph(dependency_graph=_chain_graph())
    deps = graph.get_dependencies()
    assert deps["A"] == []
    assert deps["B"] == ["A"]
    assert deps["C"] == ["B"]


# ---------------------------------------------------------------------------
# -- get_dependency_conflicts
# ---------------------------------------------------------------------------


def test_get_dependency_conflicts_names_kinds_of_direct_prerequisites() -> None:
    dependency_graph = nx.DiGraph()
    dependency_graph.add_edge("A", "B", conflict_kinds={"room"})
    dependency_graph.add_edge("B", "C", conflict_kinds={"teacher", "class"})
    graph = make_graph(dependency_graph=dependency_graph)

    conflicts = graph.get_dependency_conflicts()

    # C does not list A: only direct prerequisites carry a reason.
    assert conflicts == {"A": {}, "B": {"A": ["room"]}, "C": {"B": ["class", "teacher"]}}


def test_get_dependency_conflicts_in_cycle_uses_the_prerequisite_edge() -> None:
    # B takes a room A vacates, A takes a teacher B vacates.
    dependency_graph = nx.DiGraph()
    dependency_graph.add_edge("A", "B", conflict_kinds={"room"})
    dependency_graph.add_edge("B", "A", conflict_kinds={"teacher"})
    graph = make_graph(dependency_graph=dependency_graph)

    conflicts = graph.get_dependency_conflicts()

    assert conflicts == {"A": {"B": ["teacher"]}, "B": {"A": ["room"]}}


# ---------------------------------------------------------------------------
# -- ordering & class clustering
# ---------------------------------------------------------------------------


def test_order_change_groups_clusters_by_shared_classes() -> None:
    # Three independent changes; A and C share class X, B has class Y. The
    # class-aware topological sort keeps the two X groups adjacent.
    dependency_graph = nx.DiGraph()
    dependency_graph.add_nodes_from(["A", "B", "C"])
    graph = make_graph(
        dependency_graph=dependency_graph,
        sessions_by_change_key={
            "A": {"classes": ["X"]},
            "B": {"classes": ["Y"]},
            "C": {"classes": ["X"]},
        },
    )

    groups = graph.order_change_groups_using_graph()

    assert groups == [["A"], ["C"], ["B"]]


def test_order_change_groups_respects_dependency_order() -> None:
    dependency_graph = nx.DiGraph()
    dependency_graph.add_edges_from([("A", "B")])
    graph = make_graph(
        dependency_graph=dependency_graph,
        sessions_by_change_key={"A": {"classes": ["X"]}, "B": {"classes": ["Y"]}},
    )

    groups = graph.order_change_groups_using_graph()

    # A depends on B, so B must be ordered before A (predecessors first).
    assert groups == [["A"], ["B"]]


def test_topological_sort_by_classes_prefers_class_overlap_then_stable_order() -> None:
    graph = make_graph(
        sessions_by_change_key={
            "A": {"classes": ["X"]},
            "B": {"classes": ["Y"]},
            "C": {"classes": ["X"]},
            "D": {"classes": ["Z"]},
        },
    )
    independent = nx.DiGraph()
    for node, member in enumerate("ABCD"):
        independent.add_node(node, members={member})

    order = graph.topological_sort_by_classes(independent)

    # Nothing depends on anything, so every group is ready from the start. A
    # comes first (lowest class, then lowest id); C follows because it shares
    # class X with A; B and D share nothing with C, so they fall back to class order.
    assert order == [0, 2, 1, 3]


def test_topological_sort_by_classes_keeps_dependencies_ahead_of_class_overlap() -> None:
    graph = make_graph(
        sessions_by_change_key={
            "A": {"classes": ["X"]},
            "B": {"classes": ["Y"]},
            "C": {"classes": ["X"]},
        },
    )
    chained = nx.DiGraph()
    for node, member in enumerate("ABC"):
        chained.add_node(node, members={member})
    # C can only be emitted after B, even though it shares class X with A.
    chained.add_edge(1, 2)

    assert graph.topological_sort_by_classes(chained) == [0, 1, 2]


# ---------------------------------------------------------------------------
# -- exchange classification
# ---------------------------------------------------------------------------


def _swap_graph(start_times: dict[str, tuple[int, int]]) -> ExportGraph:
    dependency_graph = nx.DiGraph()
    dependency_graph.add_edges_from([("a", "b"), ("b", "a")])
    return make_graph(
        changes={
            session_id: {"start_time": {"old": old, "new": new}}
            for session_id, (old, new) in start_times.items()
        },
        sessions_by_change_key={
            session_id: {
                "id": session_id,
                "start_time": new,
                "duration": 2,
                "weekday": "monday",
                "week": "2026-01-05",
                "classes": [session_id],
            }
            for session_id, (_old, new) in start_times.items()
        },
        dependency_graph=dependency_graph,
    )


def test_exact_time_swap_is_classified_as_exchange() -> None:
    graph = _swap_graph({"a": (830, 1000), "b": (1000, 830)})
    assert graph.get_graph_ordered_modifications() == [("a", "exchange"), ("b", "exchange")]


def test_offset_time_cycle_is_classified_as_move() -> None:
    graph = _swap_graph({"a": (830, 1030), "b": (1000, 830)})
    assert graph.get_graph_ordered_modifications() == [("a", "move"), ("b", "move")]


def test_is_exact_time_exchange_false_for_single_session_group() -> None:
    graph = _swap_graph({"a": (830, 1000), "b": (1000, 830)})
    assert graph.is_exact_time_exchange(["a"]) is False


def test_is_exact_time_exchange_false_when_session_missing_from_snapshots() -> None:
    graph = _swap_graph({"a": (830, 1000), "b": (1000, 830)})
    graph.sessions_by_change_key.pop("b")
    assert graph.is_exact_time_exchange(["a", "b"]) is False


def test_time_placement_key_is_comparable_tuple() -> None:
    placement = TimePlacement(time_slots=(510, 540), weekday="monday", week="2026-01-05")
    assert ExportGraph.time_placement_key(placement) == ((510, 540), "monday", "2026-01-05")


# ---------------------------------------------------------------------------
# -- week range
# ---------------------------------------------------------------------------


def test_build_week_range_contiguous_weeks() -> None:
    weeks = ["2026-01-05", "2026-01-12", "2026-01-19"]
    assert ExportGraph.build_week_range(weeks) == {
        "start": "2026-01-05",
        "end": "2026-01-19",
        "contiguous": True,
    }


def test_build_week_range_non_contiguous_weeks() -> None:
    weeks = ["2026-01-05", "2026-01-19"]
    result = ExportGraph.build_week_range(weeks)
    assert result["start"] == "2026-01-05"
    assert result["end"] == "2026-01-19"
    assert result["contiguous"] is False


def test_build_week_range_single_week_is_contiguous() -> None:
    result = ExportGraph.build_week_range(["2026-01-05"])
    assert result == {"start": "2026-01-05", "end": "2026-01-05", "contiguous": True}


def test_build_week_range_dedupes_and_sorts_weeks() -> None:
    weeks = ["2026-01-12", "2026-01-05", "2026-01-12"]
    result = ExportGraph.build_week_range(weeks)
    assert result["start"] == "2026-01-05"
    assert result["end"] == "2026-01-12"
    assert result["contiguous"] is True


def test_build_week_range_accepts_date_objects() -> None:
    weeks = [datetime.date(2026, 1, 5), datetime.date(2026, 1, 12)]
    result = ExportGraph.build_week_range(weeks)
    assert result["start"] == "2026-01-05"
    assert result["contiguous"] is True


def test_build_week_range_empty_when_no_parseable_weeks() -> None:
    assert ExportGraph.build_week_range(["not-a-date", None]) == {
        "start": None,
        "end": None,
        "contiguous": False,
    }


# ---------------------------------------------------------------------------
# -- groupable_changes
# ---------------------------------------------------------------------------


def test_groupable_changes_drops_week_field() -> None:
    changes = {
        "week": {"old": "2026-01-05", "new": "2026-01-12"},
        "start_time": {"old": 830, "new": 1000},
    }
    assert ExportGraph.groupable_changes(changes) == {"start_time": {"old": 830, "new": 1000}}


def test_groupable_changes_leaves_non_week_changes_untouched() -> None:
    changes = {"start_time": {"old": 830, "new": 1000}}
    assert ExportGraph.groupable_changes(changes) == changes


# ---------------------------------------------------------------------------
# -- session snapshot & class helpers
# ---------------------------------------------------------------------------


def _snapshot(session_id: str, **overrides: object) -> dict:
    base = {
        "id": session_id,
        "original_block_id": "block",
        "start_time": 830,
        "duration": 2,
        "weekday": "monday",
        "week": "2026-01-05",
        "room_ids": ("r1",),
        "teacher_ids": ("t1",),
        "class_ids": ("c1",),
        "rooms": ["B101"],
        "teachers": (),
        "classes": ["1LEIC01"],
        "subjects": (),
    }
    base.update(overrides)
    return base


def test_get_public_session_data_strips_graph_only_id_fields() -> None:
    graph = make_graph(initial_sessions={"s1": _snapshot("s1")})

    public = graph.get_public_session_data("s1")

    assert "room_ids" not in public
    assert "teacher_ids" not in public
    assert "class_ids" not in public
    assert public["id"] == "s1"
    assert public["rooms"] == ["B101"]
    assert public["classes"] == ["1LEIC01"]


def test_get_session_classes_sorted_string_tuple() -> None:
    graph = make_graph(
        sessions_by_change_key={"s1": {"classes": ["1LEIC02", "1LEIC01"]}},
    )
    assert graph.get_session_classes("s1") == ("1LEIC01", "1LEIC02")


def test_get_session_classes_empty_for_unknown_session() -> None:
    graph = make_graph(sessions_by_change_key={})
    assert graph.get_session_classes("missing") == ()


def test_get_group_classes_unions_across_sessions() -> None:
    graph = make_graph(
        sessions_by_change_key={
            "s1": {"classes": ["X"]},
            "s2": {"classes": ["Y", "X"]},
        },
    )
    assert graph.get_group_classes(["s1", "s2"]) == ("X", "Y")


def test_sort_group_by_classes_orders_by_classes_then_id() -> None:
    graph = make_graph(
        sessions_by_change_key={
            "s2": {"classes": ["X"]},
            "s1": {"classes": ["X"]},
            "s3": {"classes": ["Y"]},
        },
    )
    assert graph.sort_group_by_classes({"s1", "s2", "s3"}) == ["s1", "s2", "s3"]


# ---------------------------------------------------------------------------
# -- sort_session_ids_by_week / build_group_modifications
# ---------------------------------------------------------------------------


def test_sort_session_ids_by_week_orders_by_public_week() -> None:
    graph = make_graph(
        initial_sessions={
            "a": _snapshot("a", week="2026-01-12"),
            "b": _snapshot("b", week="2026-01-05"),
        },
    )
    assert graph.sort_session_ids_by_week(["a", "b"]) == ["b", "a"]


def test_build_group_modifications_returns_single_session_changes_verbatim() -> None:
    changes = {"a": {"start_time": {"old": 830, "new": 1000}}}
    graph = make_graph(changes=changes)
    assert graph.build_group_modifications(["a"]) == changes["a"]


def test_build_group_modifications_drops_week_for_recurring_group() -> None:
    changes = {
        "a": {
            "week": {"old": "2026-01-05", "new": "2026-01-12"},
            "start_time": {"old": 830, "new": 1000},
        },
    }
    graph = make_graph(changes=changes)
    assert graph.build_group_modifications(["a", "b"]) == {
        "start_time": {"old": 830, "new": 1000},
    }


# ---------------------------------------------------------------------------
# -- build_modification_steps
# ---------------------------------------------------------------------------


def _independent_changes(*session_ids: str) -> nx.DiGraph:
    """Dependency graph in which no change depends on another."""
    dependency_graph = nx.DiGraph()
    dependency_graph.add_nodes_from(session_ids)
    return dependency_graph


def test_build_modification_steps_single_move_step() -> None:
    changes = {"a": {"start_time": {"old": 830, "new": 1000}}}
    graph = make_graph(
        changes=changes,
        initial_sessions={"a": _snapshot("a", original_block_id="block")},
        original_block_weeks={"block": ["2026-01-05"]},
        sessions_by_change_key={},
        dependency_graph=_independent_changes("a"),
    )

    steps = build_steps(graph)

    assert len(steps) == 1
    step = steps[0]
    assert step["type"] == "move"
    assert step["session_ids"] == ["a"]
    # ``modifications`` is re-serialized through ExportSessionModifications, which
    # lists only the columns that changed.
    assert step["modifications"] == {"start_time": {"old": 830, "new": 1000}}
    assert step["dependencies"] == []
    assert step["applies_to_all_weeks"] is True
    assert step["week_range"] == {
        "start": "2026-01-05",
        "end": "2026-01-05",
        "contiguous": True,
    }


def test_build_modification_steps_groups_recurring_block_across_weeks() -> None:
    changes = {
        "a": {"start_time": {"old": 830, "new": 1000}},
        "b": {"start_time": {"old": 830, "new": 1000}},
    }
    graph = make_graph(
        changes=changes,
        initial_sessions={
            "a": _snapshot("a", original_block_id="block", week="2026-01-05"),
            "b": _snapshot("b", original_block_id="block", week="2026-01-12"),
        },
        original_block_weeks={"block": ["2026-01-05", "2026-01-12"]},
        sessions_by_change_key={},
        dependency_graph=_independent_changes("a", "b"),
    )

    steps = build_steps(graph)

    # Same block + same groupable change -> one grouped step across both weeks.
    assert len(steps) == 1
    step = steps[0]
    assert step["session_ids"] == ["a", "b"]
    assert step["weeks"] == ["2026-01-05", "2026-01-12"]
    assert step["applies_to_all_weeks"] is True
    assert step["week_range"]["contiguous"] is True


def test_build_modification_steps_partial_block_is_not_all_weeks() -> None:
    changes = {"a": {"start_time": {"old": 830, "new": 1000}}}
    graph = make_graph(
        changes=changes,
        initial_sessions={"a": _snapshot("a", original_block_id="block", week="2026-01-05")},
        original_block_weeks={"block": ["2026-01-05", "2026-01-12"]},
        sessions_by_change_key={},
        dependency_graph=_independent_changes("a"),
    )

    steps = build_steps(graph)

    assert steps[0]["applies_to_all_weeks"] is False


def test_build_modification_steps_distinct_changes_stay_separate() -> None:
    changes = {
        "a": {"start_time": {"old": 830, "new": 1000}},
        "b": {"start_time": {"old": 900, "new": 1100}},
    }
    graph = make_graph(
        changes=changes,
        initial_sessions={
            "a": _snapshot("a", original_block_id="block_a", week="2026-01-05"),
            "b": _snapshot("b", original_block_id="block_b", week="2026-01-05"),
        },
        original_block_weeks={"block_a": ["2026-01-05"], "block_b": ["2026-01-05"]},
        sessions_by_change_key={},
        dependency_graph=_independent_changes("a", "b"),
    )

    steps = build_steps(graph)

    assert len(steps) == 2
    assert {tuple(step["session_ids"]) for step in steps} == {("a",), ("b",)}


def test_build_modification_steps_exchange_type_wins_within_group() -> None:
    # Block x moves 08:30 -> 10:00 in both weeks, but only in the first week does
    # it swap places with block y. The grouped step for x is still an exchange.
    changes = {
        "a1": {"start_time": {"old": 830, "new": 1000}},
        "a2": {"start_time": {"old": 830, "new": 1000}},
        "b1": {"start_time": {"old": 1000, "new": 830}},
    }
    dependency_graph = _independent_changes("a1", "a2", "b1")
    dependency_graph.add_edge("a1", "b1", conflict_kinds={"room"})
    dependency_graph.add_edge("b1", "a1", conflict_kinds={"room"})
    graph = make_graph(
        changes=changes,
        initial_sessions={
            "a1": _snapshot("a1", original_block_id="x", week="2026-01-05"),
            "a2": _snapshot("a2", original_block_id="x", week="2026-01-12"),
            "b1": _snapshot("b1", original_block_id="y", week="2026-01-05", start_time=1000),
        },
        original_block_weeks={"x": ["2026-01-05", "2026-01-12"], "y": ["2026-01-05"]},
        sessions_by_change_key={
            "a1": _snapshot("a1", week="2026-01-05", start_time=1000),
            "a2": _snapshot("a2", week="2026-01-12", start_time=1000),
            "b1": _snapshot("b1", week="2026-01-05", start_time=830),
        },
        dependency_graph=dependency_graph,
    )

    steps = {step["original_block_id"]: step for step in build_steps(graph)}

    assert steps["x"]["session_ids"] == ["a1", "a2"]
    assert steps["x"]["type"] == "exchange"
    assert steps["y"]["type"] == "exchange"
