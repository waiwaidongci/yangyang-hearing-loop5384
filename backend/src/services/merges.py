"""Merge-aware physical-hall partition, late records, and acceptance gates.

The merge history is append-only.  A retraction is a new record pointing at the
record it cancels, so the partition that backed any earlier signature can be
reconstructed.  Whether a result is still formal-exportable is decided from the
merge records in force at the moment of the check, never from a cached flag, so
a correction and a signature that race each other still resolve to the
partition that actually took effect.
"""

from dataclasses import dataclass

from sqlalchemy import select

from src.constants.workflow import Decision
from src.domain.auditoria import (
    CANDIDATE,
    HISTORICAL,
    MIXED,
    HallPartition,
    PartitionSnapshot,
    validate_ledger,
)
from src.domain.records import parse_rows

# Bump when partition semantics change so older stored snapshots are not trusted.
PARTITION_VERSION = 1
COLLISION = "collision"
COLLISION_PREFIX = "候选厅与历史同厅"


@dataclass(frozen=True, slots=True)
class MergeState:
    """The active merge pairs and the highest revision among them."""

    pairs: tuple[tuple[str, str], ...]
    revision: int

    def partition(self) -> HallPartition:
        return HallPartition(self.pairs, revision=self.revision)


def _active(records) -> list:
    retracted = {record.retracts_id for record in records if record.retracts_id is not None}
    return [record for record in records
            if record.retracts_id is None and record.id not in retracted
            and record.left_label != record.right_label]


def state(session) -> MergeState:
    from src.models.merge import HallMerge

    active = _active(list(session.scalars(select(HallMerge).order_by(HallMerge.id))))
    return MergeState(tuple((record.left_label, record.right_label) for record in active),
                      revision=max((record.id for record in active), default=0))


def labels_of(rows) -> tuple[str, ...]:
    return tuple(sorted({str(row["auditorium_id"]).strip() for row in rows}))


def roles_of(rows) -> dict[str, str]:
    roles: dict[str, set[str]] = {}
    for row in rows:
        result = str(row["measurement_result"]).strip()
        roles.setdefault(str(row["auditorium_id"]).strip(), set()).add(
            CANDIDATE if result == "pending" else HISTORICAL)
    return {label: MIXED if len(found) > 1 else next(iter(found)) for label, found in roles.items()}


def snapshot_of(merge_state: MergeState, rows) -> PartitionSnapshot:
    return merge_state.partition().snapshot(labels_of(rows), roles_of(rows))


def stored_partition(snapshot: PartitionSnapshot) -> dict:
    """The JSON kept on a run so its split can be replayed and checked."""
    return {**snapshot.as_dict(), "version": PARTITION_VERSION}


def conflict_reasons(rows, snapshot: PartitionSnapshot) -> list[str]:
    """The hard-blocking reasons this ledger cannot be split by these entities."""
    mapping = snapshot.mapping()
    reasons = []
    historical = {mapping[str(row["auditorium_id"]).strip()] for row in rows
                  if str(row["measurement_result"]).strip() != "pending"}
    candidates = {mapping[str(row["auditorium_id"]).strip()] for row in rows
                  if str(row["measurement_result"]).strip() == "pending"}
    shared = historical & candidates
    if shared:
        labels = sorted({str(row["auditorium_id"]).strip() for row in rows
                         if mapping[str(row["auditorium_id"]).strip()] in shared})
        reasons.append(f"{COLLISION_PREFIX}：{'、'.join(labels)}")
    return reasons


def ledger_compliant(rows, snapshot: PartitionSnapshot) -> tuple[bool, list[str]]:
    """Whether the ledger can be evaluated at all under this partition."""
    reasons = conflict_reasons(rows, snapshot)
    if reasons:
        return False, reasons
    try:
        validate_ledger(parse_rows(rows, snapshot), snapshot)
    except ValueError as error:
        return False, [str(error)]
    return True, []


def dataset_gate(session, rows) -> list[str]:
    """Blockers for importing or queueing this ledger under the active merges."""
    return conflict_reasons(rows, snapshot_of(state(session), rows))


def run_compliance(session, run) -> tuple[bool, list[str]]:
    """Whether a run still rests on the partition in force right now.

    A merge that leaves this ledger's grouping untouched keeps the fingerprint,
    so unaffected results stay usable.  A merge that changes the grouping makes
    the recorded fingerprint stale; a merge that puts a candidate in history's
    physical hall also fails the ledger check.
    """
    from src.models.dataset import Dataset

    stored = run.partition or {}
    if stored.get("version") != PARTITION_VERSION:
        return False, ["运行未记录并号划分，须重算"]
    dataset = session.get(Dataset, run.dataset_id)
    if dataset is None:
        return False, ["来源台账不存在"]
    current = snapshot_of(state(session), dataset.rows)
    if current.fingerprint != stored.get("fingerprint"):
        return False, ["并号记录已改变本次运行的留出划分，旧成绩暂停验收"]
    return ledger_compliant(dataset.rows, current)


def approval_effective(session, run, review) -> bool:
    """Whether a stored review still backs the run's current partition."""
    if review is None:
        return False
    if review.decision == Decision.REJECTED:
        return True
    if review.decision != Decision.APPROVED:
        return False
    compliant, _ = run_compliance(session, run)
    return compliant


def pending_conflicts(session) -> bool:
    from src.models.merge import HallMergeConflict

    return session.scalar(
        select(HallMergeConflict.id)
        .where(HallMergeConflict.resolved_at.is_(None)).limit(1)
    ) is not None


def _classify(rows, snapshot: PartitionSnapshot) -> tuple[str | None, str | None]:
    reasons = conflict_reasons(rows, snapshot)
    if reasons:
        return COLLISION, "；".join(reasons)
    try:
        validate_ledger(parse_rows(rows, snapshot), snapshot)
    except ValueError as error:
        return COLLISION, str(error)
    return None, None


def scan_conflicts(session, stamp) -> list:
    """Re-check every ledger under the active partition and store conflicts.

    Runs whenever the merge history changes (new record, retraction, explicit
    rescan) and once per import, so a ledger whose candidate hall now shares a
    physical hall with history is visibly paused until it is corrected or the
    merge is withdrawn.  Conflicts also self-resolve once the ledger is clean.
    """
    from src.models.dataset import Dataset
    from src.models.merge import HallMergeConflict

    current = state(session)
    created = []
    for dataset in session.scalars(select(Dataset).order_by(Dataset.id)):
        snapshot = snapshot_of(current, dataset.rows)
        kind, detail = _classify(dataset.rows, snapshot)
        open_conflicts = list(session.scalars(
            select(HallMergeConflict)
            .where(HallMergeConflict.dataset_id == dataset.id,
                   HallMergeConflict.resolved_at.is_(None))))
        if kind is None:
            for conflict in open_conflicts:
                conflict.resolved_at = stamp
            continue
        if open_conflicts:
            for conflict in open_conflicts:
                conflict.merge_id = current.revision
                conflict.kind = kind
                conflict.detail = detail
            continue
        conflict = HallMergeConflict(merge_id=current.revision, kind=kind,
                                     dataset_id=dataset.id, detail=detail, created_at=stamp)
        session.add(conflict)
        created.append(conflict)
    return created


def pending_conflicts_for(session, dataset_id: int) -> list:
    from src.models.merge import HallMergeConflict

    return list(session.scalars(
        select(HallMergeConflict)
        .where(HallMergeConflict.dataset_id == dataset_id,
               HallMergeConflict.resolved_at.is_(None))
        .order_by(HallMergeConflict.id)))


def apply_record(session, left: str, right: str, note: str, actor_id, stamp):
    """Append a merge record, then re-scan; a late record may pause results."""
    from src.models.merge import HallMerge

    record = HallMerge(left_label=left, right_label=right, note=note,
                       created_by=actor_id, created_at=stamp)
    session.add(record)
    session.flush()
    scan_conflicts(session, stamp)
    return record


def retract(session, merge_id: int, note: str, actor_id, stamp):
    """Cancel an active merge by appending a retraction record."""
    from src.models.merge import HallMerge

    original = session.get(HallMerge, merge_id)
    if original is None:
        raise LookupError("找不到并号记录")
    if original.retracts_id is not None:
        raise ValueError("该记录本身是撤回记录，不能再撤回")
    if session.scalar(select(HallMerge.id).where(HallMerge.retracts_id == merge_id).limit(1)):
        raise ValueError("该并号记录已经撤回")
    record = HallMerge(left_label=original.left_label, right_label=original.right_label,
                       note=note, retracts_id=merge_id, created_by=actor_id, created_at=stamp)
    session.add(record)
    session.flush()
    scan_conflicts(session, stamp)
    return record


def record_info(record, retracted_ids: set[int]) -> dict:
    return {
        "id": record.id,
        "left_label": record.left_label,
        "right_label": record.right_label,
        "note": record.note,
        "retracts_id": record.retracts_id,
        "created_at": record.created_at,
        "active": (record.retracts_id is None and record.id not in retracted_ids
                   and record.left_label != record.right_label),
    }


def list_records(session) -> list[dict]:
    from src.models.merge import HallMerge

    records = list(session.scalars(select(HallMerge).order_by(HallMerge.id.desc()).limit(200)))
    all_records = list(session.scalars(select(HallMerge)))
    retracted_ids = {record.retracts_id for record in all_records if record.retracts_id is not None}
    return [record_info(record, retracted_ids) for record in records]


def status_info(session) -> dict:
    from src.models.merge import HallMerge, HallMergeConflict

    current = state(session)
    conflicts = list(session.scalars(
        select(HallMergeConflict).where(HallMergeConflict.resolved_at.is_(None))
        .order_by(HallMergeConflict.id)))
    return {
        "merge_revision": current.revision,
        "active_pairs": [list(pair) for pair in current.pairs],
        "partition_version": PARTITION_VERSION,
        "record_count": len(list(session.scalars(select(HallMerge)))),
        "pending_conflicts": [
            {"merge_id": conflict.merge_id, "kind": conflict.kind,
             "dataset_id": conflict.dataset_id, "detail": conflict.detail,
             "created_at": conflict.created_at}
            for conflict in conflicts
        ],
    }
