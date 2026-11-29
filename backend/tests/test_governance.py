"""End-to-end governance: late merges pause old acceptance, retraction restores it."""

import pytest

from src.config.database import Session
from src.constants.workflow import Decision, Role, RunStatus
from src.domain.fixtures import demo_rows
from src.models.account import Account
from src.models.review import Review
from src.models.run import Run
from src.services import merges, reviews, runs
from src.services.catalog import add_dataset
from src.services.execution import claim, execute
from src.utils.security import hash_password


@pytest.fixture()
def session(tmp_path, monkeypatch):
    from src.config import database
    from src.models import account, audit, dataset, merge, review, run  # noqa: F401  (register tables)
    database.Base.metadata.drop_all(database.engine)
    database.Base.metadata.create_all(database.engine)
    db = Session()
    try:
        admin = Account(email='admin@demo.local', role=Role.ADMIN, password_hash=hash_password('Demo-2611!'))
        db.add(admin)
        db.flush()
        dataset_row = add_dataset(db, 'ledger', demo_rows(), admin.id)
        db.commit()
        yield db, admin, dataset_row
    finally:
        db.close()


def _run(db, dataset_row, settings=None):
    snapshot = merges.snapshot_of(merges.state(db), dataset_row.rows)
    run = Run(label='analysis', dataset_id=dataset_row.id, created_by=1,
              created_at='now', status=RunStatus.QUEUED, settings=settings or {},
              partition=merges.stored_partition(snapshot))
    db.add(run)
    db.commit()
    return run.id


def _execute(db):
    job = claim()
    assert job is not None
    execute(job)


def _approve(db, admin, run_id):
    payload = type('P', (), {'decision': Decision.APPROVED, 'note': 'checked'})()
    return reviews.submit(db, run_id, payload, admin)


def test_approval_then_late_merge_pauses_then_retraction_restores(session):
    db, admin, dataset_row = session
    run_id = _run(db, dataset_row)
    _execute(db)
    db.expire_all()
    _approve(db, admin, run_id)
    db.expire_all()

    run = db.get(Run, run_id)
    review = db.get(Review, run_id)
    assert runs.acceptance(db, run, review) == runs.ACCEPTANCE_APPROVED
    assert runs.export_table(db, run_id, 'metrics', admin)['key'] == 'metrics'

    # Late renumbering record: CIN-01 and CIN-02 are actually the same hall.
    merges.apply_record(db, 'CIN-01', 'CIN-02', 'renumbered', admin.id, 'later')
    db.commit()
    db.expire_all()
    run = db.get(Run, run_id)
    review = db.get(Review, run_id)
    assert runs.acceptance(db, run, review) == runs.ACCEPTANCE_PAUSED
    with pytest.raises(Exception) as error:
        runs.export_table(db, run_id, 'metrics', admin)
    assert '暂停验收' in str(error.value)

    # The signed record itself survives and can be read back.
    detail = db.get(Review, run_id)
    assert detail.decision == Decision.APPROVED
    assert detail.note == 'checked'
    assert run.result['metrics']['historical_auditorium_count'] == 8

    # Retracting the late merge restores the old partition and the acceptance.
    merges.retract(db, merges.state(db).revision, 'typed wrong hall', admin.id, 'later2')
    db.commit()
    db.expire_all()
    run = db.get(Run, run_id)
    review = db.get(Review, run_id)
    assert runs.acceptance(db, run, review) == runs.ACCEPTANCE_APPROVED
    assert runs.export_table(db, run_id, 'metrics', admin)['key'] == 'metrics'


def test_late_merge_into_candidate_hall_blocks_new_runs(session):
    db, admin, dataset_row = session
    merges.apply_record(db, 'CIN-01', 'CIN-09', 'same physical hall', admin.id, 'later')
    db.commit()
    db.expire_all()
    assert merges.pending_conflicts_for(db, dataset_row.id)
    payload = type('P', (), {'dataset_id': dataset_row.id, 'label': 'next run', 'settings': {}})()
    with pytest.raises(Exception) as error:
        runs.create_run(db, payload, admin)
    assert '并号冲突' in str(error.value)


def test_merge_of_unrelated_labels_keeps_acceptance(session):
    db, admin, dataset_row = session
    run_id = _run(db, dataset_row)
    _execute(db)
    db.expire_all()
    _approve(db, admin, run_id)
    db.expire_all()
    merges.apply_record(db, 'LIB-A', 'LIB-B', '另一门店', admin.id, 'later')
    db.commit()
    db.expire_all()
    run = db.get(Run, run_id)
    review = db.get(Review, run_id)
    assert runs.acceptance(db, run, review) == runs.ACCEPTANCE_APPROVED


def test_late_merge_between_queue_and_worker_stops_computation(session):
    db, admin, dataset_row = session
    run_id = _run(db, dataset_row)
    # The correction lands after the run was queued and before the worker runs.
    merges.apply_record(db, 'CIN-01', 'CIN-02', 'late', admin.id, 'later')
    db.commit()
    db.expire_all()
    _execute(db)
    db.expire_all()
    run = db.get(Run, run_id)
    assert run.status == RunStatus.FAILED
    assert '并号记录已改变' in run.error
    with pytest.raises(Exception):
        _approve(db, admin, run_id)


def test_late_merge_into_candidate_pauses_existing_approval(session):
    db, admin, dataset_row = session
    run_id = _run(db, dataset_row)
    _execute(db)
    db.expire_all()
    _approve(db, admin, run_id)
    db.expire_all()
    # CIN-01 is history, CIN-09 a candidate whose pending seats must stay separate.
    merges.apply_record(db, 'CIN-01', 'CIN-09', '旧号与新号同厅', admin.id, 'later')
    db.commit()
    db.expire_all()
    run = db.get(Run, run_id)
    review = db.get(Review, run_id)
    assert runs.acceptance(db, run, review) == runs.ACCEPTANCE_PAUSED
    assert merges.pending_conflicts_for(db, dataset_row.id)
    # The signed record and its metrics remain readable to the owner.
    assert review.decision == Decision.APPROVED
    assert run.result['metrics']['candidate_seat_count'] > 0
    # Recomputation under the corrected partition stops.
    payload = type('P', (), {'dataset_id': dataset_row.id, 'label': '重算', 'settings': {}})()
    with pytest.raises(Exception) as error:
        runs.create_run(db, payload, admin)
    assert '并号冲突' in str(error.value)


def test_export_uses_partition_in_force_at_request_time(session):
    db, admin, dataset_row = session
    run_id = _run(db, dataset_row)
    _execute(db)
    db.expire_all()
    _approve(db, admin, run_id)
    db.expire_all()
    # Signature already exists; the correction lands afterwards.  The formal
    # export must reflect the partition in force at request time, not the
    # partition that happened to be current when the signature was written.
    merges.apply_record(db, 'CIN-01', 'CIN-02', 'late correction', admin.id, 'later')
    db.commit()
    db.expire_all()
    review = db.get(Review, run_id)
    assert review.decision == Decision.APPROVED
    with pytest.raises(Exception):
        runs.export_table(db, run_id, 'items', admin)
    # A fresh compliant recomputation under the effective partition can be signed.
    retry = _run(db, dataset_row)
    _execute(db)
    db.expire_all()
    _approve(db, admin, retry)
    db.expire_all()
    retry_run = db.get(Run, retry)
    retry_review = db.get(Review, retry)
    assert runs.acceptance(db, retry_run, retry_review) == runs.ACCEPTANCE_APPROVED
    assert runs.export_table(db, retry, 'items', admin)['key'] == 'items'
