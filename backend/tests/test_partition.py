"""Merge records must group old/new hall numbers into physical entities."""

import pytest

from src.domain.auditoria import HallPartition
from src.domain.fixtures import demo_rows
from src.domain.records import parse_rows


def renumbered_rows(old: str, new: str, split_at: int):
    """Move candidate rows of ``old`` to ``new`` and give ``old`` no candidates."""
    rows = []
    for row in demo_rows():
        row = dict(row)
        if row['auditorium_id'] == old:
            row['auditorium_id'] = new
        rows.append(row)
    return rows


def test_partition_is_transitive_and_symmetric():
    partition = HallPartition([('A', 'B'), ('B', 'C')])
    assert partition.find('A') == partition.find('C')
    assert partition.find('A') == partition.find('B')
    snapshot = partition.snapshot(['A', 'C', 'Z'])
    assert snapshot.mapping() == {'A': 'A', 'C': 'A', 'Z': 'Z'}


def test_snapshot_scope_ignores_unrelated_merge():
    partition = HallPartition([('A', 'B'), ('X', 'Y')])
    scoped = partition.snapshot(['A', 'B'])
    assert len(scoped.entities) == 1
    assert scoped.entities[0].labels == ('A', 'B')


def test_fingerprint_tracks_grouping_only():
    base = HallPartition([('A', 'B')]).snapshot(['A', 'B', 'C'])
    unrelated = HallPartition([('A', 'B'), ('X', 'Y')]).snapshot(['A', 'B', 'C'])
    assert base.fingerprint == unrelated.fingerprint
    changed = HallPartition([('A', 'C')]).snapshot(['A', 'B', 'C'])
    assert changed.fingerprint != base.fingerprint


def test_shared_entity_between_history_and_candidates_is_rejected():
    rows = demo_rows()
    # CIN-10 is a candidate hall; merge it with a historical hall.
    ledger = parse_rows(rows)
    snapshot = HallPartition([('CIN-01', 'CIN-10')]).snapshot(ledger.labels, ledger.roles())
    with pytest.raises(ValueError, match='候选厅与历史同厅'):
        parse_rows(rows, snapshot)

    analysis_snapshot = HallPartition([('CIN-01', 'CIN-10')]).snapshot(ledger.labels, ledger.roles())
    from src.domain.evaluation import analyze
    with pytest.raises(ValueError, match='候选厅与历史同厅'):
        analyze(ledger, {}, analysis_snapshot)


def test_merged_history_entities_reduce_fold_count():
    from src.domain.evaluation import analyze

    rows = demo_rows()
    ledger = parse_rows(rows)
    baseline = analyze(ledger, {})
    merged = HallPartition([('CIN-01', 'CIN-02')]).snapshot(ledger.labels, ledger.roles())
    combined = analyze(ledger, {}, merged)
    assert combined['metrics']['historical_auditorium_count'] == baseline['metrics']['historical_auditorium_count'] - 1
    fold = next(item for item in combined['details']['folds'] if item['labels'] == ['CIN-01', 'CIN-02'])
    assert fold['auditorium_id'] == 'CIN-01'
    assert fold['seat_count'] == 144


def test_nested_layers_share_the_same_entity_split():
    """The interaction model and the main-effects model must share folds."""
    from src.domain.evaluation import analyze

    rows = demo_rows()
    ledger = parse_rows(rows)
    merged = HallPartition([('CIN-02', 'CIN-03')]).snapshot(ledger.labels, ledger.roles())
    result = analyze(ledger, {}, merged)
    assert len(result['details']['folds']) == 7
    assert result['metrics']['historical_auditorium_count'] == 7
    for fold in result['details']['folds']:
        assert 'main_effects_brier' in fold and 'interaction_brier' in fold
    assert result['items']
    assert all(item['auditorium_entity_id'] for item in result['items'])


def test_inner_selection_uses_entity_groups_not_labels():
    """A pair of renumbered labels must not leak across the inner split either.

    Being in the same entity means they are always on the same side of every
    inner validation fold, so the recorded folds equal the merged entity count
    while a label-only split would produce more.
    """
    from src.domain.evaluation import analyze

    rows = demo_rows()
    ledger = parse_rows(rows)
    merged = HallPartition([('CIN-01', 'CIN-02'), ('CIN-03', 'CIN-04')]).snapshot(ledger.labels, ledger.roles())
    result = analyze(ledger, {}, merged)
    entity_ids = [fold['auditorium_id'] for fold in result['details']['folds']]
    assert len(entity_ids) == len(set(entity_ids)) == 6
    assert 'CIN-02' not in entity_ids and 'CIN-04' not in entity_ids


def test_old_and_new_numbers_interleaved_in_one_ledger_are_grouped():
    from src.domain.evaluation import analyze

    rows = []
    for row in demo_rows():
        row = dict(row)
        if row['auditorium_id'] == 'CIN-01' and row['zone_id'] == 'REAR':
            row['auditorium_id'] = 'CIN-101'  # same hall recorded under a new number
        rows.append(row)
    ledger = parse_rows(rows)
    merged = HallPartition([('CIN-01', 'CIN-101')]).snapshot(ledger.labels, ledger.roles())
    result = analyze(ledger, {}, merged)
    fold = next(item for item in result['details']['folds'] if item['auditorium_id'] == 'CIN-01')
    assert fold['labels'] == ['CIN-01', 'CIN-101']
    assert fold['seat_count'] == 72
