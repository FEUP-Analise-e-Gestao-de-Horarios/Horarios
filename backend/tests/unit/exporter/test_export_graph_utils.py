"""Unit tests for :mod:`src.exporter.export_graph_utils`.

Pure helpers, no database or HTTP. These functions are the shared primitives
the whole exporter graph is built on:

* ``convert_to_minutes`` / ``get_time_slots`` — the ``HHMM``/``HH:MM`` → 30-min
  slot expansion every placement node depends on.
* ``parse_week_date`` — parses a week both before and after JSON serialization.
"""

import datetime

from pytest import mark

from src.exporter.export_graph_utils import (
    convert_to_minutes,
    get_time_slots,
    parse_week_date,
)

# ---------------------------------------------------------------------------
# -- convert_to_minutes
# ---------------------------------------------------------------------------


@mark.parametrize(
    ("value", "expected"),
    [
        (830, 510),
        (800, 480),
        (0, 0),
        (2359, 23 * 60 + 59),
        (1000, 600),
        (930, 570),
        ("830", 510),
        ("8:30", 510),
        ("08:30", 510),
        ("0:00", 0),
        ("23:59", 23 * 60 + 59),
        ("9:05", 9 * 60 + 5),
    ],
)
def test_convert_to_minutes_hhmm_and_colon_forms(value: int | str, expected: int) -> None:
    assert convert_to_minutes(value) == expected


def test_convert_to_minutes_colon_form_takes_precedence_over_int_parsing() -> None:
    # A string with a colon is split on ``:``; without it the string is treated
    # as an HHMM integer.
    assert convert_to_minutes("10:15") == 10 * 60 + 15
    assert convert_to_minutes("1015") == 10 * 60 + 15


def test_convert_to_minutes_single_digit_int_is_minutes_only() -> None:
    # 9 -> 9 // 100 * 60 + 9 % 100 == 0 + 9 == 9 (nine minutes past midnight).
    assert convert_to_minutes(9) == 9


# ---------------------------------------------------------------------------
# -- get_time_slots
# ---------------------------------------------------------------------------


@mark.parametrize(
    ("start_time", "duration", "expected"),
    [
        (830, 2, (510, 540)),
        (830, 1, (510,)),
        (830, 0, ()),
        (1000, 3, (600, 630, 660)),
        ("8:30", 2, (510, 540)),
        ("8:30", 4, (510, 540, 570, 600)),
    ],
)
def test_get_time_slots_expands_into_30_minute_steps(
    start_time: int | str,
    duration: int,
    expected: tuple[int, ...],
) -> None:
    assert get_time_slots(start_time, duration) == expected


def test_get_time_slots_accepts_string_duration() -> None:
    # duration is coerced via ``int(duration)``.
    assert get_time_slots(830, "2") == (510, 540)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# -- parse_week_date
# ---------------------------------------------------------------------------


def test_parse_week_date_returns_date_unchanged() -> None:
    value = datetime.date(2026, 1, 5)
    assert parse_week_date(value) is value


def test_parse_week_date_parses_iso_string() -> None:
    assert parse_week_date("2026-01-05") == datetime.date(2026, 1, 5)


@mark.parametrize("value", ["not-a-date", "2026-13-99", "", "2026/01/05"])
def test_parse_week_date_returns_none_for_bad_strings(value: str) -> None:
    assert parse_week_date(value) is None


@mark.parametrize("value", [123, None, 12.5, True])
def test_parse_week_date_returns_none_for_non_date_non_str(value: object) -> None:
    assert parse_week_date(value) is None  # type: ignore[arg-type]
