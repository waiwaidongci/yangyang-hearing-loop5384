import json

from fastapi import HTTPException
from sqlalchemy import select

from src.constants.workflow import Decision, Role, RunStatus
from src.domain.auditoria import PartitionSnapshot
from src.domain.spec import PARAMETERS
from src.models.review import Review
from src.models.run import Run
from src.services import merges
from src.services.audit import record, utc_stamp
from src.services.catalog import get_dataset
from src.services.queue import notify_worker

# A run's stored acceptance is only ever derived, never cached on the row.
ACCEPTANCE_APPROVED = 'approved'
ACCEPTANCE_PAUSED = 'paused'
ACCEPTANCE_PENDING = 'pending'
ACCEPTANCE_REJECTED = 'rejected'


def acceptance(session, run, review) -> str:
    if review is None:
        return ACCEPTANCE_PENDING
    if review.decision == Decision.REJECTED:
        return ACCEPTANCE_REJECTED
    if review.decision == Decision.APPROVED:
        return ACCEPTANCE_APPROVED if merges.approval_effective(session, run, review) else ACCEPTANCE_PAUSED
    return ACCEPTANCE_PENDING


def run_info(session, run, review):
    fields = ('id', 'label', 'dataset_id', 'created_at', 'status', 'settings')
    state = acceptance(session, run, review)
    return {
        **{key: getattr(run, key) for key in fields},
        'decision': review.decision if review else None,
        'acceptance': state,
        'partition': _public_partition(run.partition),
    }


def _public_partition(stored):
    if not stored:
        return None
    if stored.get('version') == merges.PARTITION_VERSION:
        return {**PartitionSnapshot.from_dict(stored).as_dict(), 'version': stored['version']}
    return {'version': stored.get('version'), 'merge_revision': stored.get('merge_revision'),
            'fingerprint': stored.get('fingerprint')}


def list_runs(session, actor):
    statement = select(Run, Review).outerjoin(Review, Run.id == Review.run_id).order_by(Run.id.desc()).limit(100)
    rows = [(run, review) for run, review in session.execute(statement)]
    infos = [run_info(session, run, review) for run, review in rows]
    if actor.role == Role.VIEWER:
        infos = [info for info in infos if info['acceptance'] == ACCEPTANCE_APPROVED]
    return infos


def get_run(session, run_id, actor):
    run = session.get(Run, run_id)
    review = session.get(Review, run_id)
    visible = run is not None and (
        actor.role != Role.VIEWER or acceptance(session, run, review) == ACCEPTANCE_APPROVED)
    if not visible:
        raise LookupError('找不到可查看的运行')
    return run, review


def create_run(session, payload, actor):
    dataset = get_dataset(session, payload.dataset_id)
    merges.scan_conflicts(session, utc_stamp())
    if payload.settings.keys() - PARAMETERS.keys():
        raise ValueError('存在本项目未定义的运行参数')
    json.dumps(payload.settings, allow_nan=False)
    conflicts = merges.pending_conflicts_for(session, dataset.id)
    if conflicts:
        raise HTTPException(409, '该台账存在未解决的并号冲突，暂不能排算：' + conflicts[0].detail)
    snapshot = merges.snapshot_of(merges.state(session), dataset.rows)
    compliant, reasons = merges.ledger_compliant(dataset.rows, snapshot)
    if not compliant:
        raise ValueError('按当前并号记录无法完成留出划分：' + '；'.join(reasons))
    partition = merges.stored_partition(snapshot)
    run = Run(label=payload.label, dataset_id=payload.dataset_id, created_by=actor.id,
              created_at=utc_stamp(), status=RunStatus.QUEUED, settings=payload.settings,
              partition=partition)
    session.add(run)
    session.flush()
    record(session, 'run.queued', run.id, actor.id)
    session.commit()
    notify_worker()
    return run_info(session, run, None)


def export_table(session, run_id, key, actor):
    run, review = get_run(session, run_id, actor)
    state = acceptance(session, run, review)
    if state == ACCEPTANCE_PAUSED:
        raise HTTPException(409, '并号更正后旧成绩暂停验收，请重算并重新签发后再正式导出')
    if state != ACCEPTANCE_APPROVED:
        raise HTTPException(409, '复核通过后可下载正式 CSV')
    if key == 'items':
        rows = run.result['items']
        columns = list(dict.fromkeys(column for row in rows for column in row))
        return {'key': key, 'columns': columns, 'rows': rows}
    if key == 'metrics':
        rows = [{'metric': metric, 'value': value if type(value) in (int, float) else json.dumps(value, ensure_ascii=False)}
                for metric, value in run.result['metrics'].items()]
        return {'key': key, 'columns': ['metric', 'value'], 'rows': rows}
    raise LookupError('找不到结果表')
