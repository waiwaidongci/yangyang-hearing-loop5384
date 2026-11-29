"""CSV, analysis options, and the fixed feature vocabulary."""

TITLE = "无障碍影院感应环路座位复核"
COLUMNS = (
    "auditorium_id", "zone_id", "seat_id", "edge_distance_m", "metal_index",
    "pickup_tilt_deg", "adjacent_overlap_index", "measurement_result",
)
PARAMETERS = {
    "max_interactions": {"label": "最多交互项", "type": "integer", "min": 0, "max": 2, "default": 2},
    "risk_threshold": {"label": "重测风险阈值", "type": "number", "min": 0, "max": 1, "default": 0.45},
    "remeasure_budget": {"label": "重测座位预算", "type": "integer", "min": 0, "max": 5000, "default": 8},
}
EXAMPLE_OPTIONS = {key: field["default"] for key, field in PARAMETERS.items()}

MAIN_EFFECTS = ("edge_proximity", "metal_index", "pickup_coupling_loss", "adjacent_overlap_index")
INTERACTIONS = {
    "edge_x_metal": {
        "factors": ("edge_proximity", "metal_index"),
        "check": "在标记座位和同排邻座复测，记录环路边缘及邻近金属构件的位置。",
    },
    "tilt_x_overlap": {
        "factors": ("pickup_coupling_loss", "adjacent_overlap_index"),
        "check": "固定拾音高度，记录拾音角度，分别在相邻环路关闭和开启时复测。",
    },
}
