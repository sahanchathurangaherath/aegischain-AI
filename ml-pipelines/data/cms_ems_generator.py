from __future__ import annotations

import numpy as np
import pandas as pd


def generate_cms_wastage_dataset(n_rows: int = 800, seed: int = 42) -> pd.DataFrame:
    """Synthetic CMS fabric wastage dataset matching ORIGIN cutting floor physics."""
    rng = np.random.default_rng(seed)
    planned_qty = rng.integers(100, 2500, size=n_rows)
    marker_eff = np.clip(rng.normal(84.5, 4.0, size=n_rows), 68.0, 96.0)
    lay_defects = rng.poisson(lam=4.5, size=n_rows)
    shade_lots = rng.integers(1, 6, size=n_rows)

    base = np.maximum(1.2, (100.0 - marker_eff) * 0.26)
    defect_pen = np.minimum(9.0, lay_defects * 0.24)
    shade_pen = (shade_lots - 1) * 0.65
    noise = rng.normal(0.0, 0.75, size=n_rows)
    wastage_pct = np.clip(base + defect_pen + shade_pen + noise, 0.8, 25.0)

    return pd.DataFrame(
        {
            "planned_qty": planned_qty.astype(int),
            "marker_efficiency_pct": np.round(marker_eff, 2),
            "recent_lay_qc_defects": lay_defects.astype(int),
            "shade_lot_count": shade_lots.astype(int),
            "wastage_pct": np.round(wastage_pct, 3),
        }
    )


TECHNIQUE_TO_CODE = {"PRINT": 0, "HEAT_TRANSFER": 1, "WASH": 2, "EMBROIDERY": 3}
TECHNIQUE_FACTOR = {0: 1.0, 1: 0.9, 2: 1.25, 3: 1.4}


def generate_ems_turnaround_dataset(n_rows: int = 800, seed: int = 99) -> pd.DataFrame:
    """Synthetic EMS embellishment vendor turnaround dataset."""
    rng = np.random.default_rng(seed)
    tech_code = rng.integers(0, 4, size=n_rows)
    bundle_qty = rng.integers(50, 2000, size=n_rows)
    daily_cap = rng.integers(250, 1500, size=n_rows)
    reliability = np.clip(rng.normal(90.0, 7.0, size=n_rows), 60.0, 100.0)
    days_ex_factory = rng.integers(2, 18, size=n_rows)

    tf = np.array([TECHNIQUE_FACTOR[int(c)] for c in tech_code])
    load_days = (bundle_qty / daily_cap) * tf
    rel_pen = np.maximum(0.0, (100.0 - reliability) / 18.0)
    noise = rng.normal(0.0, 0.45, size=n_rows)
    turnaround_days = np.clip(1.1 + load_days + rel_pen + noise, 0.7, 20.0)

    return pd.DataFrame(
        {
            "technique_code": tech_code.astype(int),
            "bundle_qty": bundle_qty.astype(int),
            "vendor_daily_capacity": daily_cap.astype(int),
            "vendor_reliability_score": np.round(reliability, 2),
            "days_until_ex_factory": days_ex_factory.astype(int),
            "turnaround_days": np.round(turnaround_days, 3),
        }
    )
