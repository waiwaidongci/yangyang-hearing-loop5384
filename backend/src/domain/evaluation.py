"""Nested leave-one-auditorium-out selection, ablation, and candidate scoring."""

from itertools import combinations
from math import isfinite
from statistics import mean

import numpy as np

from .auditoria import PartitionSnapshot, validate_ledger
from .decisions import make_plan
from .fitting import L2_PENALTY, feature_matrix, fit
from .records import SeatLedger
from .spec import INTERACTIONS, MAIN_EFFECTS, PARAMETERS, TITLE


def _settings(options: dict) -> dict:
    if not isinstance(options, dict):
        raise ValueError("运行参数必须是对象。")
    unknown = options.keys() - PARAMETERS.keys()
    if unknown:
        raise ValueError(f"未知运行参数：{', '.join(sorted(map(str, unknown)))}。")

    settings = {}
    for key, field in PARAMETERS.items():
        value = options.get(key, field["default"])
        if field["type"] == "integer":
            if type(value) is not int or not field["min"] <= value <= field["max"]:
                raise ValueError(f"{key} 必须是 {field['min']} 至 {field['max']} 之间的整数。")
        elif type(value) not in (float, int) or not field["min"] <= value <= field["max"] or not isfinite(value):
            raise ValueError(f"{key} 必须是 {field['min']} 至 {field['max']} 之间的有限数。")
        settings[key] = value
    return settings


def _brier(actual: np.ndarray, predicted: np.ndarray) -> float:
    return float(np.mean((actual - predicted)**2))


def _select(
    features: np.ndarray, labels: np.ndarray, groups: np.ndarray,
    choices: tuple[tuple[str, ...], ...],
) -> tuple[str, ...]:
    if len(choices) == 1:
        return choices[0]
    hall_masks = [groups == hall for hall in np.unique(groups)]
    best_choice = choices[0]
    best_brier = float("inf")
    for choice in choices:
        scores = []
        for validation in hall_masks:
            training = ~validation
            model = fit(features[training], labels[training], choice)
            predictions, _ = model.score(features[validation])
            scores.append(_brier(labels[validation], predictions))
        score = mean(scores)
        if score < best_brier - 1e-12:
            best_choice = choice
            best_brier = score
    return best_choice


def analyze(rows: SeatLedger, options: dict, partition: PartitionSnapshot | None = None) -> dict:
    """Evaluate on held-out physical halls and rank seats in separate ones.

    Both the outer held-out fold and the inner interaction selection group
    seats by physical auditorium (after renumbering merges), never by the
    printed label, so an old/new number pair cannot leak across the split.
    """
    if not isinstance(rows, SeatLedger):
        raise ValueError("分析输入必须由 parse_rows 生成。")
    if partition is None:
        partition = PartitionSnapshot.unchanged(
            tuple(sorted({seat.auditorium_id for seat in rows.historical + rows.candidates}))
        )
    validate_ledger(rows, partition)
    mapping = partition.mapping()
    settings = _settings(options)
    choices = tuple(choice for size in range(settings["max_interactions"] + 1)
                    for choice in combinations(INTERACTIONS, size))
    features = feature_matrix(rows.historical)
    candidate_features = feature_matrix(rows.candidates)
    labels = np.array([seat.failed for seat in rows.historical], dtype=float)
    groups = np.array([mapping[seat.auditorium_id] for seat in rows.historical])
    folds = []
    try:
        for hall in sorted(set(groups.tolist())):
            held_out = groups == hall
            training = ~held_out
            train_x, train_y, train_groups = features[training], labels[training], groups[training]
            selected = _select(train_x, train_y, train_groups, choices)
            risks, _ = fit(train_x, train_y, selected).score(features[held_out])
            reference, _ = fit(train_x, train_y, ()).score(features[held_out])
            folds.append({
                "auditorium_id": hall,
                "labels": list(partition.entity(hall).labels),
                "seat_count": int(held_out.sum()),
                "failure_count": int(labels[held_out].sum()),
                "mean_failure_risk": float(risks.mean()),
                "selected_interactions": list(selected),
                "interaction_brier": _brier(labels[held_out], risks),
                "main_effects_brier": _brier(labels[held_out], reference),
            })
        selected = _select(features, labels, groups, choices)
        risks, contributions = fit(features, labels, selected).score(candidate_features)
        baseline, _ = fit(features, labels, ()).score(candidate_features)
    except np.linalg.LinAlgError as error:
        raise ValueError("该台账的座位风险模型无法完成数值拟合。") from error
    if not np.isfinite(risks).all() or not np.isfinite(baseline).all() or not np.isfinite(contributions).all():
        raise ValueError("候选座位风险计算产生非有限结果。")

    candidate_mapping = [mapping[seat.auditorium_id] for seat in rows.candidates]
    items = make_plan(rows.candidates, risks, baseline, contributions, selected,
                      settings["risk_threshold"], settings["remeasure_budget"], candidate_mapping)
    interaction_brier = mean(fold["interaction_brier"] for fold in folds)
    main_effects_brier = mean(fold["main_effects_brier"] for fold in folds)
    return {
        "metrics": {
            "historical_auditorium_count": len(folds),
            "historical_seat_count": len(rows.historical),
            "historical_failure_count": int(labels.sum()),
            "candidate_auditorium_count": len({mapping[seat.auditorium_id] for seat in rows.candidates}),
            "candidate_seat_count": len(items),
            "interaction_oof_brier": interaction_brier,
            "main_effects_oof_brier": main_effects_brier,
            "oof_brier_improvement": main_effects_brier - interaction_brier,
            "remeasure_count": sum(item["decision"] == "remeasure" for item in items),
            "deferred_count": sum(item["decision"] == "defer_budget" for item in items),
        },
        "items": items,
        "details": {
            "title": TITLE,
            "options": settings,
            "estimator": "L2 logistic regression",
            "l2_penalty": L2_PENALTY,
            "main_effects": list(MAIN_EFFECTS),
            "interaction_formulas": {
                "edge_x_metal": "max(0, 1 − edge_distance_m / 2) × metal_index",
                "tilt_x_overlap": "(1 − cos(pickup_tilt_deg × π / 180)) × adjacent_overlap_index",
            },
            "interaction_rationale": {
                "edge_x_metal": "边缘位置及附近金属可能共同改变局部磁场。2 米是本模型的边缘距离缩放参数。",
                "tilt_x_overlap": "拾音轴偏离目标磁场时，目标信号投影减小，相邻环路串扰可能更显著。",
            },
            "selection": "外层整厅留出用于消融评估。内层整厅留出按影厅等权的平均 Brier 分数选交互，同分优先较少交互。",
            "brier_definition": "每厅计算风险概率与实测失败标签之差的平方均值，再对各厅等权平均。分数越低越好。",
            "auditorium_partition": {
                "merge_revision": partition.merge_revision,
                "fingerprint": partition.fingerprint,
                "entities": [entity.as_dict() for entity in partition.entities],
            },
            "folds": folds,
            "candidate_interactions": list(selected),
            "intended_use": "只用于排序候选座位及安排复测。影厅完整性依赖导入台账、座位清单与并号记录核对。",
        },
    }
