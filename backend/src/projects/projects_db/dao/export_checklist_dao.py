from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.projects.projects_db.models.export_checklist_item import ExportChecklistItem


class ExportChecklistDAO:
    """Data access object for the exporter work items the user has ticked off.

    Each row is a single ``item_key``, and a key being stored means that item
    is ticked. The keys are built by the frontend and are opaque here.

    Not a ``BaseDAO`` subclass: the table is a single-column set of keys, so none
    of the inherited single-UUID-PK helpers fit.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_checked_item_keys(self) -> list[str]:
        """Return every ticked ``item_key``, sorted."""
        return list(
            self.session.scalars(
                select(ExportChecklistItem.item_key).order_by(ExportChecklistItem.item_key),
            ).all(),
        )

    def set_checked(self, item_key: str, checked: bool) -> list[str]:
        """Tick or untick one item. Ticking an item that is already ticked changes nothing.

        Returns every ticked ``item_key`` after the change, sorted.
        """
        if checked:
            self.session.merge(ExportChecklistItem(item_key=item_key))
        else:
            self.session.execute(
                delete(ExportChecklistItem).where(ExportChecklistItem.item_key == item_key),
            )
        return self.get_checked_item_keys()

    def clear_checked_items(self) -> list[str]:
        """Untick every item.

        Returns the ticked keys after the change, which is always an empty list.
        """
        self.session.execute(delete(ExportChecklistItem))
        return []
