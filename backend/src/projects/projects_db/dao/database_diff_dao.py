import random
import re
import string
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypedDict

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from src.projects.projects_db.base import Base
from src.projects.projects_db.dao.base_dao import DBRecordKey

type DBAlias = str
"""SQLite schema alias assigned to a database attached on the current connection.

A ``DBAlias`` is the symbolic name used in SQLite statements such as
``ATTACH DATABASE ... AS <alias>``. Once attached, the alias qualifies tables
in cross-database comparisons, for example ``other_alias.some_table``.

Aliases yielded by :meth:`DatabaseDiffDAO.attached_db` are random 8-character lowercase
ASCII identifiers and are safe to pass to
:meth:`DatabaseDiffDAO.get_added_removed_records` and :meth:`DatabaseDiffDAO.get_changes_only`.
"""


type DBRecord = dict[str, Any]
"""A database row serialized as a plain ``dict`` keyed by column name."""


class AddedRemovedRecords(TypedDict):
    """Rows present only in the current database or only in an attached one.

    Attributes:
        added: Rows that exist in the current ``main`` database but not in the
            attached database.
        removed: Rows that exist in the attached database but not in the current
            ``main`` database.
    """

    added: list[DBRecord]
    removed: list[DBRecord]


class ColumnChange(TypedDict):
    """Before-and-after values for one changed column on a matched record.

    Attributes:
        old: Value stored in the attached database.
        new: Value stored in the current ``main`` database.
    """

    old: Any
    new: Any


type RecordChanges = dict[str, ColumnChange | AddedRemovedRecords]
"""Changed columns for a single record, keyed by column name."""


type ChangedRecords = dict[DBRecordKey, RecordChanges]
"""Field-level changes for records present in both compared databases.

Structure::

    ChangedRecords[primary_key][column_name] = {"old": old_value, "new": new_value}
"""


_SQLITE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class DatabaseDiffDAO:
    """Compares the current database with another SQLite database attached to its connection."""

    def __init__(self, session: Session) -> None:
        self.session = session

    @contextmanager
    def attached_db(self, other_db_path: str | Path) -> Generator[DBAlias]:
        """Attach another SQLite database for the duration of a ``with`` block.

        The database is detached when the block exits, even if it raises, so a
        failure cannot leave it attached to the pooled connection.

        Args:
            other_db_path: Filesystem path to the SQLite database file to
                attach.

        Yields:
            The generated alias that qualifies tables from the attached
            database inside the block.
        """
        alias: DBAlias = "".join(random.choices(string.ascii_lowercase, k=8))
        quoted_alias = self.quote_identifier(alias)

        conn = self.session.connection()
        conn.execute(
            text(f"ATTACH DATABASE :db_path AS {quoted_alias}"),
            {"db_path": str(other_db_path)},
        )
        try:
            yield alias
        finally:
            conn.execute(text(f"DETACH DATABASE {quoted_alias}"))

    @staticmethod
    def quote_identifier(identifier: str) -> str:
        return '"' + identifier.replace('"', '""') + '"'

    @staticmethod
    def validate_db_alias(alias: str) -> DBAlias:
        if not _SQLITE_IDENTIFIER_RE.fullmatch(alias):
            raise ValueError(
                "Database aliases must be valid SQLite identifiers "
                "(letters, digits, and underscores; cannot start with a digit).",
            )
        return alias

    def qualified_table_name(self, db_alias: str, table_name: str) -> str:
        return f"{self.quote_identifier(db_alias)}.{self.quote_identifier(table_name)}"

    def get_added_removed_records(
        self,
        other_db_alias: DBAlias,
        table_name: str,
        columns: Sequence[str] | None = None,
    ) -> AddedRemovedRecords:
        """Return rows that exist only in the current or only in an attached database.

        The comparison is performed against the same table in another SQLite
        database attached to the current connection. Two rows are the same row
        when every compared column is equal.

        Args:
            other_db_alias: Alias yielded by :meth:`attached_db`.
            table_name: Table to compare. It must exist in both databases.
            columns: Columns to compare and return. Omit to compare whole rows.

        Returns:
            A mapping with two lists of row dictionaries holding the compared
            columns: ``added`` contains rows present in ``main`` but not in the
            attached database, and ``removed`` contains rows present in the
            attached database but not in ``main``.
        """
        other_alias = self.validate_db_alias(other_db_alias)
        current_table = self.qualified_table_name("main", table_name)
        other_table = self.qualified_table_name(other_alias, table_name)
        selected = (
            ", ".join(self.quote_identifier(column) for column in columns) if columns else "*"
        )

        conn = self.session.connection()

        added_query = text(
            f"""
            SELECT {selected} FROM {current_table}
            EXCEPT
            SELECT {selected} FROM {other_table}
            """,
        )
        removed_query = text(
            f"""
            SELECT {selected} FROM {other_table}
            EXCEPT
            SELECT {selected} FROM {current_table}
            """,
        )

        added = [dict(row) for row in conn.execute(added_query).mappings().all()]
        removed = [dict(row) for row in conn.execute(removed_query).mappings().all()]

        return {
            "added": added,
            "removed": removed,
        }

    def get_changes_only(self, model: type[Base], other_db_alias: DBAlias) -> ChangedRecords:
        """Return field-level diffs for records present in both compared databases.

        Records are matched by primary key. If a row exists in only one
        database, it is excluded from this result and should be obtained from
        :meth:`get_added_removed_records` instead. If a primary-key value itself
        changes, SQLite will surface that as one removed row and one added row.

        Args:
            model: The model whose table is compared.
            other_db_alias: Alias yielded by :meth:`attached_db`.

        Returns:
            A mapping keyed by primary-key value. Each value contains only the
            columns whose values differ, with ``old`` coming from the attached
            database and ``new`` coming from the current ``main`` database.
        """
        other_alias = self.validate_db_alias(other_db_alias)
        mapper = inspect(model)
        pk_names = [column.name for column in mapper.primary_key]
        columns = [attr.key for attr in mapper.column_attrs if attr.key not in pk_names]
        table_name = model.__tablename__

        if not columns:
            return {}

        conn = self.session.connection()

        current_alias = "current_row"
        other_row_alias = "other_row"
        current_table = self.qualified_table_name("main", table_name)
        other_table = self.qualified_table_name(other_alias, table_name)

        select_pk_cols = ", ".join(
            [
                f"{current_alias}.{self.quote_identifier(pk_name)} "
                f"AS {self.quote_identifier(pk_name)}"
                for pk_name in pk_names
            ],
        )
        select_cols = ", ".join(
            [
                f"{current_alias}.{self.quote_identifier(column)} "
                f"AS {self.quote_identifier(f'{column}_new')}, "
                f"{other_row_alias}.{self.quote_identifier(column)} "
                f"AS {self.quote_identifier(f'{column}_old')}"
                for column in columns
            ],
        )
        join_clause = " AND ".join(
            [
                f"{current_alias}.{self.quote_identifier(pk_name)} = "
                f"{other_row_alias}.{self.quote_identifier(pk_name)}"
                for pk_name in pk_names
            ],
        )
        where_clause = " OR ".join(
            [
                f"{current_alias}.{self.quote_identifier(column)} IS NOT "
                f"{other_row_alias}.{self.quote_identifier(column)}"
                for column in columns
            ],
        )

        query = text(
            f"""
            SELECT {select_pk_cols}, {select_cols}
            FROM {current_table} AS {current_alias}
            INNER JOIN {other_table} AS {other_row_alias}
                ON {join_clause}
            WHERE {where_clause}
        """,
        )

        results = conn.execute(query).mappings().all()

        diffs: ChangedRecords = {}
        for row in results:
            pk_value: DBRecordKey
            if len(pk_names) == 1:
                pk_value = row[pk_names[0]]
            else:
                pk_value = tuple(row[pk_name] for pk_name in pk_names)

            changes: RecordChanges = {
                column: {
                    "old": row[f"{column}_old"],
                    "new": row[f"{column}_new"],
                }
                for column in columns
                if row[f"{column}_old"] != row[f"{column}_new"]
            }
            diffs[pk_value] = changes

        return diffs
