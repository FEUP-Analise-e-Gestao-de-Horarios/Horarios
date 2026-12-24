from collections.abc import Hashable, Iterable, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from src.projects.projects_db.base import Base

type DBRecordKey = Hashable
"""Hashable primary-key value that identifies a single database record.

For tables with a single-column primary key, this is that scalar value.
For composite primary keys, this is a tuple ordered exactly like the model's
declared primary-key columns.
"""


class BaseDAO[T: Base]:
    """Generic base DAO providing CRUD operations for a single SQLAlchemy model."""

    def __init__(
        self,
        model: type[T],
        session: Session,
        *,
        flush_on_create: bool = True,
    ) -> None:
        """Initialize the DAO with a model class and database session.

        Args:
            model: The SQLAlchemy model class this DAO manages.
            session: The SQLAlchemy session used for database operations.
            flush_on_create: If True, flush the session after each create call.
        """
        self.model = model
        self.session = session
        self.flush_on_create = flush_on_create

    def get(self, primary_key: DBRecordKey) -> T | None:
        """Retrieve a single record by its primary key.

        Args:
            primary_key: Scalar or composite primary-key value of the record.

        Returns:
            The matching model instance, or None if not found.
        """
        return self.session.get(self.model, primary_key)

    def get_multiple(self, primary_keys: Sequence[DBRecordKey]) -> list[T]:
        pk_cols = inspect(self.model).primary_key

        primary_keys = [UUID(hex=i) if isinstance(i, str) else i for i in primary_keys]

        if len(pk_cols) != 1:
            raise ValueError("get_multiple only supports single-column primary keys")

        stmt = select(self.model).where(pk_cols[0].in_(primary_keys))
        return list(self.session.scalars(stmt).all())

    def _create(self, **kwargs: Any) -> T:
        """Create a new record and flush it to the session.

        Args:
            **kwargs: Column values forwarded to the model constructor.

        Returns:
            The newly created model instance, flushed to the session.
        """
        instance = self.model(**kwargs)
        self.session.add(instance)

        if self.flush_on_create:
            self.session.flush()
        return instance

    def delete_by_id(self, primary_key: DBRecordKey) -> bool:
        """Delete a record by its primary key.

        Args:
            primary_key: Scalar or composite primary-key value of the record to
                delete.

        Returns:
            True if the record was found and deleted, False if not found.
        """
        instance = self.get(primary_key)
        if instance is None:
            return False

        self.session.delete(instance)
        return True

    def find_missing(self, ids: Iterable[UUID]) -> list[UUID]:
        """Return the subset of `ids` that don't match any row of this model.

        Deduplicates the input; order is not preserved.
        """
        unique = set(ids)
        if not unique:
            return []
        existing = set(
            self.session.scalars(select(self.model.id).where(self.model.id.in_(unique))).all(),
        )
        return list(unique - existing)
