"""Resolve auditorium renumbering into stable physical halls.

A cinema may have renumbered its auditoria.  The ledger keeps the historical
label of a hall, so the same physical hall can show up under both its old and
new number.  Merge records say which labels belong to the same physical hall;
the relation is symmetric and transitive.  Every split (the outer held-out
fold and the inner interaction selection) must group seats by the resulting
physical entity, never by the printed label.
"""

from dataclasses import dataclass
import hashlib
import json
HISTORICAL = "historical"
CANDIDATE = "candidate"
MIXED = "mixed"
UNKNOWN = "unknown"


class HallPartition:
    """Union-find over auditorium labels, built from active merge records."""

    def __init__(self, pairs=(), revision: int = 0):
        self._parent: dict[str, str] = {}
        self._size: dict[str, int] = {}
        self.revision = revision
        for left, right in pairs:
            self.union(left, right)

    def find(self, label: str) -> str:
        parent = self._parent.setdefault(label, label)
        if parent != label:
            root = self.find(parent)
            self._parent[label] = root
            return root
        return label

    def union(self, left: str, right: str) -> None:
        left_root, right_root = self.find(left), self.find(right)
        if left_root == right_root:
            return
        if self._size.get(left_root, 1) < self._size.get(right_root, 1):
            left_root, right_root = right_root, left_root
        self._parent[right_root] = left_root
        self._size[left_root] = self._size.get(left_root, 1) + self._size.get(right_root, 1)

    def components(self, labels) -> tuple[tuple[str, ...], ...]:
        """Return connected components restricted to the given labels.

        Labels absent from ``labels`` take part in the union-find (so a merge
        can be transitive through a label that is not in this ledger) but are
        not returned.  That keeps a run's partition scoped to the labels it
        actually contains: an unrelated merge does not disturb it.
        """
        groups: dict[str, list[str]] = {}
        for label in sorted({str(label) for label in labels}):
            groups.setdefault(self.find(label), []).append(label)
        return tuple(sorted((tuple(members) for members in groups.values()), key=lambda item: item[0]))

    def snapshot(self, labels, roles=None) -> "PartitionSnapshot":
        roles = roles or {}
        distinct = tuple(sorted({str(label) for label in labels}))
        entities = []
        for members in self.components(distinct):
            present = {roles.get(label, UNKNOWN) for label in members}
            role = MIXED if HISTORICAL in present and CANDIDATE in present else present.pop()
            entities.append(AuditoriumEntity(entity_id=members[0], labels=members, role=role))
        return PartitionSnapshot(
            fingerprint=_fingerprint(tuple(entity.labels for entity in entities)),
            labels=distinct,
            entities=tuple(entities),
            merge_revision=self.revision,
        )


@dataclass(frozen=True, slots=True)
class AuditoriumEntity:
    entity_id: str
    labels: tuple[str, ...]
    role: str = UNKNOWN

    def as_dict(self) -> dict:
        return {"entity_id": self.entity_id, "labels": list(self.labels), "role": self.role}


@dataclass(frozen=True, slots=True)
class PartitionSnapshot:
    """The effective grouping of one ledger's auditorium labels."""

    fingerprint: str
    labels: tuple[str, ...]
    entities: tuple[AuditoriumEntity, ...]
    merge_revision: int = 0

    @classmethod
    def unchanged(cls, labels) -> "PartitionSnapshot":
        """Treat each printed label as its own entity (no merges in effect)."""
        return HallPartition().snapshot(labels)

    def mapping(self) -> dict[str, str]:
        return {label: entity.entity_id for entity in self.entities for label in entity.labels}

    def entity(self, entity_id: str) -> AuditoriumEntity:
        for entity in self.entities:
            if entity.entity_id == entity_id:
                return entity
        raise KeyError(entity_id)

    def as_dict(self) -> dict:
        return {
            "fingerprint": self.fingerprint,
            "labels": list(self.labels),
            "auditoria": [entity.as_dict() for entity in self.entities],
            "merge_revision": self.merge_revision,
        }

    @classmethod
    def from_dict(cls, stored: dict) -> "PartitionSnapshot":
        return cls(
            fingerprint=stored["fingerprint"],
            labels=tuple(stored["labels"]),
            entities=tuple(
                AuditoriumEntity(entity_id=item["entity_id"],
                                 labels=tuple(item["labels"]),
                                 role=item.get("role", UNKNOWN))
                for item in stored["auditoria"]
            ),
            merge_revision=stored.get("merge_revision", 0),
        )


def _fingerprint(components: tuple[tuple[str, ...], ...]) -> str:
    """Hash only the grouping, never a revision.

    A merge between labels that this ledger does not contain, or a retracted
    merge that does not change the grouping, must leave the fingerprint alone
    so that unaffected results keep their acceptance.
    """
    canonical = json.dumps([list(component) for component in components], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate_ledger(rows, snapshot: PartitionSnapshot) -> None:
    """Reject ledgers whose entity halls cannot support a clean split."""
    from .records import SeatLedger

    if not isinstance(rows, SeatLedger):
        raise ValueError("分析输入必须由 parse_rows 生成。")
    mapping = snapshot.mapping()
    historical_entities = {mapping[seat.auditorium_id] for seat in rows.historical}
    candidate_entities = {mapping[seat.auditorium_id] for seat in rows.candidates}
    shared = sorted(historical_entities & candidate_entities)
    if shared:
        labels = sorted({seat.auditorium_id for seat in rows.historical + rows.candidates
                         if mapping[seat.auditorium_id] in shared})
        raise ValueError(
            "并号后候选厅与历史厅属于同一实体影厅："
            + "、".join(labels)
            + "。候选厅与历史同厅时停止计算，请核对并号记录。"
        )

    for name, failed in (("pass", False), ("fail", True)):
        entities = {mapping[seat.auditorium_id] for seat in rows.historical if seat.failed is failed}
        if len(entities) < 3:
            raise ValueError(
                f"并号后历史台账中 {name} 至少须出现在三个不同实体影厅，以支持双层留出。"
            )
