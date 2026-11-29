"""Two predefined physical interactions and a shared ridge logistic estimator."""

from dataclasses import dataclass

import numpy as np

from .records import Seat
from .spec import INTERACTIONS, MAIN_EFFECTS

L2_PENALTY = 0.008
FEATURES = MAIN_EFFECTS + tuple(INTERACTIONS)


def feature_matrix(seats: tuple[Seat, ...]) -> np.ndarray:
    """Use layout/pickup proxies and the loss of the cosine projection of the field."""
    inputs = np.array([(seat.edge_distance_m, seat.metal_index, seat.pickup_tilt_deg,
                        seat.adjacent_overlap_index) for seat in seats], dtype=float)
    features = {
        "edge_proximity": np.maximum(0, 1 - inputs[:, 0] / 2),
        "metal_index": inputs[:, 1],
        "pickup_coupling_loss": 1 - np.cos(np.deg2rad(inputs[:, 2])),
        "adjacent_overlap_index": inputs[:, 3],
    }
    for name, spec in INTERACTIONS.items():
        left, right = spec["factors"]
        features[name] = features[left] * features[right]
    return np.column_stack([features[name] for name in FEATURES])


def _probability(logits: np.ndarray) -> np.ndarray:
    return np.exp(-np.logaddexp(0, -logits))


@dataclass(frozen=True, slots=True)
class LogisticModel:
    columns: tuple[int, ...]
    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray

    def score(self, values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        contributions = (values[:, self.columns] - self.mean) / self.scale * self.weights[1:]
        logits = self.weights[0] + contributions.sum(axis=1)
        return _probability(logits), contributions[:, len(MAIN_EFFECTS):]


def fit(values: np.ndarray, labels: np.ndarray, interactions: tuple[str, ...]) -> LogisticModel:
    """Fit scaling and the logistic coefficients using just this training split."""
    columns = tuple(FEATURES.index(name) for name in MAIN_EFFECTS + interactions)
    data = values[:, columns]
    mean = data.mean(axis=0)
    spread = data.std(axis=0)
    scale = np.where(spread > 1e-12, spread, 1.0)
    design = np.column_stack((np.ones(len(data)), (data - mean) / scale))
    penalty = np.full(design.shape[1], L2_PENALTY)
    penalty[0] = 0.0
    base_rate = labels.mean()
    if not 0 < base_rate < 1:
        raise ValueError("训练分组须同时包含 pass 与 fail。")
    weights = np.zeros(design.shape[1])
    weights[0] = np.log(base_rate / (1 - base_rate))

    def loss(candidate: np.ndarray) -> float:
        logits = design @ candidate
        return float(np.mean(np.logaddexp(0, logits) - labels * logits)
                     + 0.5 * np.dot(penalty * candidate, candidate))

    for _ in range(50):
        probabilities = _probability(design @ weights)
        gradient = design.T @ (probabilities - labels) / len(data) + penalty * weights
        if np.max(np.abs(gradient)) <= 1e-8:
            return LogisticModel(columns, mean, scale, weights)
        curvature = probabilities * (1 - probabilities)
        hessian = (design.T * curvature) @ design / len(data) + np.diag(penalty)
        step = np.linalg.solve(hessian, gradient)
        current_loss = loss(weights)
        decrease = 1e-4 * np.dot(gradient, step)
        for exponent in range(24):
            fraction = 0.5**exponent
            proposal = weights - fraction * step
            if loss(proposal) <= current_loss - fraction * decrease:
                weights = proposal
                break
        else:
            raise ValueError("座位风险模型无法完成数值拟合。")
    raise ValueError("座位风险模型未收敛。")
