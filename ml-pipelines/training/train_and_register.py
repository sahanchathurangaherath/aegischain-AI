#!/usr/bin/env python3
"""
Train & register Champion (Production) and Challenger (Staging) LightGBM + CQR models
for CMS Fabric Wastage and EMS Vendor Turnaround.

Saves portable `.joblib` artifacts to `ml-pipelines/artifacts/` (mounted into `ml-inference`)
and optionally logs metrics + artifacts to MLflow/MinIO when `MLFLOW_TRACKING_URI` is set.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import joblib

from data.cms_ems_generator import generate_cms_wastage_dataset, generate_ems_turnaround_dataset
from features.contracts import validate_cms_frame, validate_ems_frame
from models.cqr_lgbm import CQRQuantileBundle, train_cqr_lgbm

ARTIFACTS_DIR = Path(os.getenv("ARTIFACTS_DIR", str(Path(__file__).resolve().parent.parent / "artifacts")))


def _log_to_mlflow_if_available(bundle: CQRQuantileBundle, artifact_path: Path) -> bool:
    uri = os.getenv("MLFLOW_TRACKING_URI")
    if not uri:
        return False
    try:
        import mlflow

        mlflow.set_tracking_uri(uri)
        mlflow.set_experiment("aegischain-origin-mlops")
        with mlflow.start_run(run_name=f"{bundle.model_name}-{bundle.stage}"):
            mlflow.log_params(
                {
                    "model_name": bundle.model_name,
                    "model_version": bundle.model_version,
                    "stage": bundle.stage,
                }
            )
            mlflow.log_metrics(
                {
                    "cqr_q_hat": bundle.cqr_q_hat,
                    "empirical_coverage": bundle.empirical_coverage,
                    "pinball_loss_q50": bundle.pinball_loss_q50,
                }
            )
            mlflow.log_artifact(str(artifact_path), artifact_path="models")
        return True
    except Exception:
        return False


def run_training_pipeline(output_dir: Path = ARTIFACTS_DIR) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)

    cms_df = validate_cms_frame(generate_cms_wastage_dataset(n_rows=800, seed=42))
    ems_df = validate_ems_frame(generate_ems_turnaround_dataset(n_rows=800, seed=99))

    cms_features = ["planned_qty", "marker_efficiency_pct", "recent_lay_qc_defects", "shade_lot_count"]
    ems_features = [
        "technique_code",
        "bundle_qty",
        "vendor_daily_capacity",
        "vendor_reliability_score",
        "days_until_ex_factory",
    ]

    bundles = [
        train_cqr_lgbm(
            cms_df,
            feature_names=cms_features,
            target_col="wastage_pct",
            model_name="cms_wastage",
            model_version="lgbm-cqr-prod-v1",
            stage="Production",
            num_leaves=15,
            n_estimators=80,
        ),
        train_cqr_lgbm(
            cms_df,
            feature_names=cms_features,
            target_col="wastage_pct",
            model_name="cms_wastage",
            model_version="lgbm-cqr-shadow-v2",
            stage="Staging",
            num_leaves=31,
            n_estimators=110,
        ),
        train_cqr_lgbm(
            ems_df,
            feature_names=ems_features,
            target_col="turnaround_days",
            model_name="ems_turnaround",
            model_version="lgbm-cqr-prod-v1",
            stage="Production",
            num_leaves=15,
            n_estimators=80,
        ),
        train_cqr_lgbm(
            ems_df,
            feature_names=ems_features,
            target_col="turnaround_days",
            model_name="ems_turnaround",
            model_version="lgbm-cqr-shadow-v2",
            stage="Staging",
            num_leaves=31,
            n_estimators=110,
        ),
    ]

    manifest: dict[str, Any] = {}
    for b in bundles:
        fname = f"{b.model_name}_{b.stage.lower()}.joblib"
        fpath = output_dir / fname
        joblib.dump(
            {
                "model_name": b.model_name,
                "model_version": b.model_version,
                "stage": b.stage,
                "feature_names": b.feature_names,
                "model_q10": b.model_q10,
                "model_q50": b.model_q50,
                "model_q90": b.model_q90,
                "cqr_q_hat": b.cqr_q_hat,
                "empirical_coverage": b.empirical_coverage,
                "pinball_loss_q50": b.pinball_loss_q50,
            },
            fpath,
        )
        mlflow_logged = _log_to_mlflow_if_available(b, fpath)
        manifest[f"{b.model_name}:{b.stage}"] = {
            "file": fname,
            "model_version": b.model_version,
            "cqr_q_hat": b.cqr_q_hat,
            "empirical_coverage": b.empirical_coverage,
            "pinball_loss_q50": b.pinball_loss_q50,
            "mlflow_logged": mlflow_logged,
        }

    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


if __name__ == "__main__":
    summary = run_training_pipeline()
    print(json.dumps(summary, indent=2))
