import json
import logging

from sqlalchemy import select, update

from src.config.database import Session
from src.constants.workflow import RunStatus
from src.domain.auditoria import PartitionSnapshot
from src.domain.evaluation import analyze
from src.domain.records import parse_rows
from src.models.dataset import Dataset
from src.models.run import Run
from src.services import merges
from src.services.audit import record, utc_stamp


def recover_jobs():
    with Session.begin() as session:
        session.execute(update(Run).where(Run.status == RunStatus.RUNNING).values(status=RunStatus.QUEUED))


def claim():
    with Session.begin() as session:
        run = session.scalar(select(Run).where(Run.status == RunStatus.QUEUED)
                             .order_by(Run.id).limit(1).with_for_update(skip_locked=True))
        if run is None:
            return None
        run.status = RunStatus.RUNNING
        record(session, 'run.started', run.id)
        return run.id, run.dataset_id


def _stored_snapshot(stored) -> PartitionSnapshot | None:
    if not stored or stored.get('version') != merges.PARTITION_VERSION:
        return None
    return PartitionSnapshot.from_dict(stored)


def _evaluate(session, dataset, settings, stored):
    """Compute only if the split queued at submission is still in force.

    A merge that arrives while the job waits can change the held-out partition
    or put a candidate hall in the same physical hall as history.  When that
    happens the result would no longer match the plan it was queued under, so
    the run stops instead of producing a stale score.
    """
    queued = _stored_snapshot(stored)
    if queued is None:
        raise ValueError('运行未记录并号划分，须重算')
    current = merges.snapshot_of(merges.state(session), dataset.rows)
    if current.fingerprint != queued.fingerprint:
        raise ValueError('并号记录已改变本次运行的留出划分，计算停止，请核对后重算')
    compliant, reasons = merges.ledger_compliant(dataset.rows, current)
    if not compliant:
        raise ValueError('；'.join(reasons))
    return analyze(parse_rows(dataset.rows, current), settings, current)


def execute(job):
    run_id, dataset_id = job
    result = None
    error_message = None
    try:
        with Session() as session:
            run = session.get(Run, run_id)
            dataset = session.get(Dataset, dataset_id)
            result = _evaluate(session, dataset, run.settings, run.partition)
        if not result['items']:
            raise ValueError('输入台账未生成可复核条目')
        json.dumps(result, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        result = None
        error_message = str(error)
    except Exception:
        logging.getLogger(__name__).exception('计算运行 %s 失败', run_id)
        result = None
        error_message = '计算遇到内部错误，请检查台账后重试。'
    with Session.begin() as session:
        run = session.get(Run, run_id)
        run.status = RunStatus.FAILED if error_message is not None else RunStatus.COMPLETED
        run.result = result
        run.error = error_message
        record(session, 'run.' + run.status, run.id)
        if error_message is not None and merges.COLLISION_PREFIX in error_message:
            merges.scan_conflicts(session, utc_stamp())
