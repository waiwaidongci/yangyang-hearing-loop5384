"""Synthetic historical logs and separate candidate halls for a cinema chain."""

from math import cos, exp, radians
from random import Random

from .spec import COLUMNS

SEED = 261129


def demo_rows() -> list[dict[str, str]]:
    """Return eight measured halls and two pending halls with three zones each."""
    generator = Random(SEED)
    rows = []
    for hall in range(1, 11):
        pending = hall > 8
        auditorium = f"CIN-{hall:02d}"
        hall_effect = generator.uniform(-0.20, 0.20)
        for zone in ("FRONT", "MID", "REAR"):
            for number in range(1, 7 if pending else 25):
                # Vary layout and pickup conditions both within and across whole halls.
                distance = round(generator.uniform(0.03, 2.30), 4)
                metal = round(generator.uniform(0.03, 0.97), 4)
                tilt = round(generator.uniform(5, 88), 4)
                overlap = round(generator.uniform(0.03, 0.97), 4)
                if pending and zone == "REAR" and number <= 3:
                    distance = round(generator.uniform(0.04, 0.22), 4)
                    metal = round(generator.uniform(0.78, 0.97), 4)
                edge = max(0.0, 1 - distance / 2)
                coupling_loss = 1 - cos(radians(tilt))
                log_odds = -2.75 + 0.28 * metal + 0.24 * overlap + hall_effect
                log_odds += 5.20 * edge * metal + 5.60 * coupling_loss * overlap
                failure = generator.random() < 1 / (1 + exp(-log_odds))
                status = "pending" if pending else "fail" if failure else "pass"
                values = (auditorium, zone, f"S{number:02d}", str(distance), str(metal),
                          str(tilt), str(overlap), status)
                rows.append(dict(zip(COLUMNS, values)))
    return rows
