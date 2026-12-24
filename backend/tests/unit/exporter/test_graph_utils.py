"""Unit tests for :mod:`src.exporter.graph_utils`.

Pure helpers the exporter graph is built on: the ``HHMM`` / ``HH:MM`` to minutes
conversion, the expansion of a session into the 30-minute slots it occupies, and
the parsing of a week given either as a date or as its ISO text.
"""

import datetime

import pytest

from src.exporter.graph_utils import convert_to_minutes, get_time_slots, parse_week_date

# ---------------------------------------------------------------------------
# -- convert_to_minutes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "minutes"),
    [
        (0, 0),
        (30, 30),
        (800, 480),
        (830, 510),
        (1000, 600),
        (1015, 615),
        (2359, 1439),
        ("830", 510),
        ("1015", 615),
    ],
)
def test_convert_to_minutes_reads_hhmm_numbers(value: int | str, minutes: int) -> None:
    assert convert_to_minutes(value) == minutes


@pytest.mark.parametrize(
    ("value", "minutes"),
    [
        ("0:00", 0),
        ("0:30", 30),
        ("8:30", 510),
        ("08:30", 510),
        ("9:05", 545),
        ("10:15", 615),
        ("23:59", 1439),
    ],
)
def test_convert_to_minutes_reads_clock_text(value: str, minutes: int) -> None:
    assert convert_to_minutes(value) == minutes


# ---------------------------------------------------------------------------
# -- get_time_slots
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start_time", "duration", "slots"),
    [
        pytest.param(830, 0, (), id="no-duration"),
        pytest.param(830, 1, (510,), id="half-an-hour"),
        pytest.param(830, 2, (510, 540), id="one-hour"),
        pytest.param(1130, 3, (690, 720, 750), id="across-the-hour"),
        pytest.param(0, 2, (0, 30), id="from-midnight"),
        pytest.param("8:30", 4, (510, 540, 570, 600), id="clock-text-start"),
    ],
)
def test_get_time_slots_lists_the_start_of_every_half_hour_occupied(
    start_time: int | str,
    duration: int,
    slots: tuple[int, ...],
) -> None:
    assert get_time_slots(start_time, duration) == slots


# ---------------------------------------------------------------------------
# -- parse_week_date
# ---------------------------------------------------------------------------


def test_parse_week_date_returns_a_date_as_it_is() -> None:
    assert parse_week_date(datetime.date(2026, 1, 5)) == datetime.date(2026, 1, 5)


def test_parse_week_date_parses_iso_text() -> None:
    assert parse_week_date("2026-01-05") == datetime.date(2026, 1, 5)


@pytest.mark.parametrize("value", ["not-a-date", "2026-13-99", "", "2026/01/05"])
def test_parse_week_date_returns_none_for_text_that_is_not_an_iso_date(value: str) -> None:
    assert parse_week_date(value) is None


@pytest.mark.parametrize("value", [None, 20260105, 12.5])
def test_parse_week_date_returns_none_for_other_types(value: object) -> None:
    assert parse_week_date(value) is None
