from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from src.projects.projects_db.base import Base


class ExportChecklistItem(Base):
    """An exporter work item the user has ticked off as done.

    Each row is an ``item_key`` naming one entry of the export: an added
    session (``added:<session id>``), a removed session
    (``removed:<session id>``) or a modification step
    (``modification:<session ids>``). The keys are built by the frontend and
    are opaque here: there is no table of work items for them to reference.

    A row existing means the item is ticked; unticking deletes the row. Rows
    are not removed when their item disappears from the export, so a key can
    outlive the change it was ticked for.
    """

    __tablename__ = "export_checklist_items"

    item_key: Mapped[str] = mapped_column(Text, primary_key=True)

    def __str__(self) -> str:
        return f"ExportChecklistItem(item_key={self.item_key!r})"

    __repr__ = __str__
