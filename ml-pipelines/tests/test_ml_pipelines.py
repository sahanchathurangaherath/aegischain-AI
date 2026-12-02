from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from data.cms_ems_generator import generate_cms_wastage_dataset
from eval.drift import evaluate_feature_drift
from features.contracts import DataContractViolation, validate_cms_frame
from training.train_and_register import run_training_pipeline


def test_pandera_rejects_invalid_cms_wastage_row() -> None:
    bad = pd.DataFrame(
        {
            "planned_qty": [-10],
            "marker_efficiency_pct": [85.0],
            "recent_lay_qc_defects": [2],
            "shade_lot_count": [1],
        }
    )
    with pytest.raises(DataContractViolation):
        validate_cms_frame(bad)


def test_drift_detector_flags_shifted_distribution() -> None:
    rng = np.random.default_rng(7)
    ref = rng.normal(84.0, 3.0, size=400)
    same = rng.normal(84.2, 3.0, size=400)
    shifted = rng.normal(72.0, 5.0, size=400)
    assert evaluate_feature_drift(ref, same)["drift_detected"] is False
    assert evaluate_feature_drift(ref, shifted)["drift_detected"] is True


def test_cqr_lgbm_training_produces_all_four_artifacts(tmp_path) -> None:
    manifest = run_training_pipeline(output_dir=tmp_path)
    assert set(manifest.keys()) == {
        "cms_wastage:Production",
        "cms_wastage:Staging",
        "ems_turnaround:Production",
        "ems_turnaround:Staging",
    }
    for entry in manifest.values():
        assert (tmp_path / entry["file"]).exists()
        assert entry["empirical_coverage"] >= 0.65
