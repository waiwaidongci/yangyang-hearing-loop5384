"""Validate seat history and keep complete candidate auditoria independent."""

from dataclasses import dataclass
from math import isfinite

from .spec import COLUMNS


@dataclass(frozen=True, slots=True)
class Seat:
    auditorium_id: str
    zone_id: str
    seat_id: str
    edge_distance_m: float
    metal_index: float
    pickup_tilt_deg: float
    adjacent_overlap_index: float
    failed: bool | None

    @property
    def key(self) -> tuple[str, str, str]:
        return self.auditorium_id, self.zone_id, self.seat_id


@dataclass(frozen=True, slots=True)
class SeatLedger:
    historical: tuple[Seat, ...]
    candidates: tuple[Seat, ...]


def _number(row: dict[str, str], column: str, line: int, upper: float | None = None) -> float:
    try:
        value = float(row[column])
    except ValueError:
        raise ValueError(f"第 {line} 行 {column} 必须是数值。") from None
    if not isfinite(value) or value < 0 or (upper is not None and value > upper):
        bounds = "大于或等于 0" if upper is None else f"在 0 至 {upper:g} 之间"
        raise ValueError(f"第 {line} 行 {column} 必须是{bounds}的有限数。")
    return value


def parse_rows(raw_rows: list[dict[str, str]]) -> SeatLedger:
    if not isinstance(raw_rows, list) or not raw_rows:
        raise ValueError("至少需要一行座位台账。")
    columns = set(COLUMNS)
    status_by_hall: dict[str, set[str]] = {}
    seats: dict[tuple[str, str, str], Seat] = {}
    for line, row in enumerate(raw_rows, start=2):
        if not isinstance(row, dict) or row.keys() != columns:
            raise ValueError(f"第 {line} 行必须包含且仅包含列 {', '.join(COLUMNS)}。")
        if any(not isinstance(row[key], str) for key in COLUMNS):
            raise ValueError(f"第 {line} 行 CSV 字段必须是字符串。")
        key = tuple(row[column].strip() for column in COLUMNS[:3])
        if not all(key):
            raise ValueError(f"第 {line} 行影厅、区域和座位编号均不能为空。")
        if key in seats:
            raise ValueError(f"第 {line} 行座位 {' / '.join(key)} 重复。")
        result = row["measurement_result"].strip()
        if result not in ("pass", "fail", "pending"):
            raise ValueError(f"第 {line} 行 measurement_result 必须是 pass、fail 或 pending。")
        seats[key] = Seat(
            *key,
            _number(row, "edge_distance_m", line),
            _number(row, "metal_index", line, 1),
            _number(row, "pickup_tilt_deg", line, 90),
            _number(row, "adjacent_overlap_index", line, 1),
            None if result == "pending" else result == "fail",
        )
        status_by_hall.setdefault(key[0], set()).add(result)

    for hall, statuses in sorted(status_by_hall.items()):
        if "pending" in statuses and len(statuses) > 1:
            raise ValueError(f"影厅 {hall} 同时包含历史和候选座位，须按整厅分开。")
    if not any("pending" in statuses for statuses in status_by_hall.values()):
        raise ValueError("至少需要一个有待复测座位的独立候选影厅。")
    for result in ("pass", "fail"):
        if sum(result in statuses for statuses in status_by_hall.values()) < 3:
            raise ValueError(f"历史台账中 {result} 至少须出现在三个不同影厅，以支持双层留出。")

    ordered = [seats[key] for key in sorted(seats)]
    return SeatLedger(tuple(seat for seat in ordered if seat.failed is not None),
                      tuple(seat for seat in ordered if seat.failed is None))
