"""Rank pending seats and allocate a bounded remeasurement plan."""

import numpy as np

from .records import Seat
from .spec import INTERACTIONS


def make_plan(
    seats: tuple[Seat, ...], risks: np.ndarray, baseline: np.ndarray,
    contributions: np.ndarray, interactions: tuple[str, ...], threshold: float, budget: int,
    entity_ids: list[str] | None = None,
) -> list[dict]:
    entity_ids = entity_ids or [seat.auditorium_id for seat in seats]
    ordered = sorted(range(len(seats)), key=lambda index: (-risks[index], entity_ids[index], seats[index].key))
    items = []
    scheduled = 0
    for rank, index in enumerate(ordered, start=1):
        seat = seats[index]
        risk = float(risks[index])
        slot = None
        if risk < threshold:
            decision = "below_threshold"
        elif scheduled >= budget:
            decision = "defer_budget"
        else:
            scheduled += 1
            slot = scheduled
            decision = "remeasure"
        driver = None
        check = "在该座位固定参考高度和拾音姿态复测，记录目标环路信号与背景信号。"
        if interactions:
            strongest = int(np.argmax(contributions[index]))
            if contributions[index, strongest] > 0:
                driver = interactions[strongest]
                check = INTERACTIONS[driver]["check"]
        items.append({
            "auditorium_id": seat.auditorium_id,
            "auditorium_entity_id": entity_ids[index],
            "zone_id": seat.zone_id,
            "seat_id": seat.seat_id,
            "failure_risk": risk,
            "main_effects_risk": float(baseline[index]),
            "priority_rank": rank,
            "remeasure_slot": slot,
            "decision": decision,
            "interaction_driver": driver,
            "recommended_check": check,
        })
    return items
