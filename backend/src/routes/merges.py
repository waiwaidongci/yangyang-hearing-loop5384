from fastapi import APIRouter

from src.controllers.dependencies import Admin, Db
from src.schemas.merges import MergeCreate, MergeInfo, MergeRetract
from src.services import merges
from src.services.audit import record, utc_stamp

router = APIRouter(prefix='/merges')


@router.get('', response_model=dict)
def status(session: Db, actor: Admin):
    return merges.status_info(session)


@router.get('/records', response_model=list[MergeInfo])
def records(session: Db, actor: Admin):
    return merges.list_records(session)


@router.post('', response_model=MergeInfo, status_code=201)
def append(payload: MergeCreate, session: Db, actor: Admin):
    if payload.left_label == payload.right_label:
        raise ValueError('并号记录两端的影厅编号必须不同')
    stamp = utc_stamp()
    entry = merges.apply_record(session, payload.left_label, payload.right_label,
                                payload.note, actor.id, stamp)
    record(session, 'merge.recorded', entry.id, actor.id)
    session.commit()
    return merges.record_info(entry, set())


@router.post('/{merge_id}/retract', response_model=MergeInfo, status_code=201)
def retract(merge_id: int, payload: MergeRetract, session: Db, actor: Admin):
    stamp = utc_stamp()
    entry = merges.retract(session, merge_id, payload.note, actor.id, stamp)
    record(session, 'merge.retracted', merge_id, actor.id)
    session.commit()
    return merges.record_info(entry, {merge_id})
