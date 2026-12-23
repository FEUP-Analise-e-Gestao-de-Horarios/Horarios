from datetime import date


def convert_to_minutes(time: int | str) -> int:
    """Convert an ``HHMM`` or ``HH:MM`` time value into minutes after midnight."""
    if isinstance(time, str) and ":" in time:
        hours, minutes = time.split(":", maxsplit=1)
        return int(hours) * 60 + int(minutes)

    time = int(time)
    return time // 100 * 60 + time % 100


def get_time_slots(start_time: int | str, duration: int) -> tuple[int, ...]:
    """Return every 30-minute slot occupied by a session."""
    start_time = convert_to_minutes(start_time)
    return tuple(start_time + i * 30 for i in range(int(duration)))


def parse_week_date(value: object) -> date | None:
    """Parse a week value produced either before or after JSON serialization."""
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None
