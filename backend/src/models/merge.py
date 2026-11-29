from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class HallMerge(Base):
    """A renumbering fact: two printed labels name the same physical hall.

    Records are never deleted.  A retraction appends a record whose
    ``retracts_id`` points at the record it cancels, so any earlier partition
    can still be reconstructed from the history that produced it.
    """

    __tablename__ = 'hall_merges'

    id: Mapped[int] = mapped_column(primary_key=True)
    left_label: Mapped[str] = mapped_column(String(64), index=True)
    right_label: Mapped[str] = mapped_column(String(64), index=True)
    note: Mapped[str] = mapped_column(Text)
    retracts_id: Mapped[int | None] = mapped_column(index=True, nullable=True)
    created_by: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[str] = mapped_column(String(32))


class HallMergeConflict(Base):
    """A late merge record that cannot be applied without operator input.

    ``kind`` is ``collision`` (a candidate seat now shares a physical hall with
    history) or ``seat_clash`` (two labels expose the same zone/seat).  The
    record stays pending until an operator resolves the ledger or withdraws it.
    """

    __tablename__ = 'hall_merge_conflicts'

    id: Mapped[int] = mapped_column(primary_key=True)
    merge_id: Mapped[int] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(16))
    dataset_id: Mapped[int] = mapped_column(index=True)
    detail: Mapped[str] = mapped_column(Text)
    resolved_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32))
