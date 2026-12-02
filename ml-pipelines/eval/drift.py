from __future__ import annotations

from typing import Any

import numpy as np
from scipy.stats import ks_2samp


def compute_psi(reference: np.ndarray, current: np.ndarray, bins: int = 10) -> float:
    quantiles = np.linspace(0, 1, bins + 1)
    edges = np.unique(np.quantile(reference, quantiles))
    if len(edges) < 3:
        return 0.0
    ref_counts, _ = np.histogram(reference, bins=edges)
    cur_counts, _ = np.histogram(current, bins=edges)
    ref_pct = np.clip(ref_counts / max(1, len(reference)), 1e-4, 1.0)
    cur_pct = np.clip(cur_counts / max(1, len(current)), 1e-4, 1.0)
    return float(np.sum((cur_pct - ref_pct) * np.log(cur_pct / ref_pct)))


def evaluate_feature_drift(
    reference: np.ndarray,
    current: np.ndarray,
    *,
    psi_threshold: float = 0.20,
    ks_alpha: float = 0.01,
) -> dict[str, Any]:
    psi = round(compute_psi(reference, current), 4)
    ks_stat, ks_p = ks_2samp(reference, current)
    drifted = psi >= psi_threshold or float(ks_p) < ks_alpha
    return {
        "psi": psi,
        "ks_statistic": round(float(ks_stat), 4),
        "ks_p_value": round(float(ks_p), 6),
        "drift_detected": drifted,
    }
