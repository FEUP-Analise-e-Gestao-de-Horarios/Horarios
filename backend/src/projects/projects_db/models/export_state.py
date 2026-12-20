from datetime import datetime

from sqlalchemy import DDL, DateTime, MetaData, Text, event, func
from sqlalchemy.orm import Mapped, mapped_column

from src.projects.projects_db.base import Base

EXPORT_DIRTY_KEY = "project_export_dirty"

# Tables the exporter reads from: a write to any of them makes the cached
# export stale.
EXPORT_DIRTY_TABLES = (
    "sessions",
    "session_rooms",
    "session_teachers",
    "sessions_classes_subject",
    "rooms",
    "teachers",
    "classes",
    "subjects",
)
EXPORT_DIRTY_ACTIONS = ("INSERT", "UPDATE", "DELETE")


class ExportState(Base):
    """Key/value exporter state, holding the flag that marks the cached export as stale."""

    __tablename__ = "export_state"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        server_default=func.current_timestamp(),
    )

    def __str__(self) -> str:
        return f"ExportState(key={self.key!r}, value={self.value!r})"

    __repr__ = __str__


def register_export_dirty_triggers(metadata: MetaData) -> None:
    """Have each exporter source table create its dirty-flag triggers when it is created."""
    for table_name in EXPORT_DIRTY_TABLES:
        for action in EXPORT_DIRTY_ACTIONS:
            event.listen(
                metadata.tables[table_name],
                "after_create",
                DDL(
                    f"""
                    CREATE TRIGGER IF NOT EXISTS export_dirty_{table_name}_{action.lower()}
                    AFTER {action} ON {table_name}
                    BEGIN
                        INSERT OR IGNORE INTO export_state (key, value, updated_at)
                        VALUES ('{EXPORT_DIRTY_KEY}', '1', CURRENT_TIMESTAMP);
                        UPDATE export_state
                        SET value = '1',
                            updated_at = CURRENT_TIMESTAMP
                        WHERE key = '{EXPORT_DIRTY_KEY}';
                    END
                    """,
                ),
            )
