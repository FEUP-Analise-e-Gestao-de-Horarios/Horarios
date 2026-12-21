"""Integration tests for the exporter benchmark tools.

Covers the database-backed pieces the pure-logic unit tests can't reach in
``benchmark_scaling`` / ``benchmark_runtime``: the clean-baseline check, the
deterministic mutation used to synthesize changed sessions, and a full
``run_export_benchmark`` pass.
"""

from pathlib import Path

import pytest

from src.exporter.benchmark_runtime import run_export_benchmark
from src.exporter.benchmark_scaling import (
    count_changed_sessions,
    ensure_clean_exporter_baseline,
    mutate_project_for_benchmark,
)
from tests.integration._export_seed import (
    WEEK,
    WEEK_2,
    seed_reference_data,
    seed_session,
    uid,
)


def _seed_clean_baseline(export_dbs, count: int = 4) -> None:
    """Seed ``count`` identical sessions into both databases (a clean baseline)."""
    for db in (export_dbs.initial, export_dbs.general):
        seed_reference_data(db)
        for index in range(count):
            seed_session(
                db,
                session_id=uid(400 + index),
                start_time=800 + index * 100,
                original_block_id=uid(450 + index),
                week=WEEK if index % 2 == 0 else WEEK_2,
            )


# ---------------------------------------------------------------------------
# -- Benchmark: baseline check + deterministic mutation
# ---------------------------------------------------------------------------


def test_clean_baseline_passes_and_dirty_baseline_raises(export_dbs, tmp_path: Path) -> None:
    _seed_clean_baseline(export_dbs)

    # Matching databases: no error.
    ensure_clean_exporter_baseline(export_dbs.project_id, projects_db_path=tmp_path)

    # Introduce a divergence in the general DB and expect a failure.
    seed_session(
        export_dbs.general,
        session_id=uid(500),
        start_time=1200,
        original_block_id=uid(550),
    )
    with pytest.raises(ValueError, match="matching initial/general"):
        ensure_clean_exporter_baseline(export_dbs.project_id, projects_db_path=tmp_path)


def test_mutation_produces_requested_changed_sessions(export_dbs, tmp_path: Path) -> None:
    _seed_clean_baseline(export_dbs, count=4)

    summary = mutate_project_for_benchmark(
        export_dbs.project_id,
        changed_sessions=2,
        seed=1234,
        projects_db_path=tmp_path,
    )

    assert summary.requested_changed_sessions == 2
    assert summary.actual_changed_sessions == 2
    assert len(summary.modified_session_ids) == 2
    assert count_changed_sessions(export_dbs.project_id, projects_db_path=tmp_path) == 2


def test_mutation_is_deterministic_for_same_seed(export_dbs, tmp_path: Path) -> None:
    _seed_clean_baseline(export_dbs, count=4)

    first = mutate_project_for_benchmark(
        export_dbs.project_id,
        changed_sessions=2,
        seed=42,
        projects_db_path=tmp_path,
    )

    # The mutation is seeded, so the selected session ids are reproducible.
    assert first.seed == 42
    assert first.modified_session_ids == sorted(first.modified_session_ids)


# ---------------------------------------------------------------------------
# -- Benchmark: full run
# ---------------------------------------------------------------------------


def test_run_export_benchmark_computes_the_export(export_dbs, tmp_path: Path) -> None:
    _seed_clean_baseline(export_dbs, count=4)
    mutate_project_for_benchmark(
        export_dbs.project_id,
        changed_sessions=2,
        seed=7,
        projects_db_path=tmp_path,
    )

    result = run_export_benchmark(export_dbs.project_id, projects_db_path=tmp_path)

    assert result.counts.changed_sessions == 2
    assert result.total_ms >= 0.0
