from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd


@dataclass
class CQRQuantileBundle:
    """LightGBM Quantile (q10/q50/q90) + Split Conformalized Quantile Regression (CQR) bundle."""

    model_name: str
    model_version: str
    stage: str
    feature_names: list[str]
    model_q10: Any
    model_q50: Any
    model_q90: Any
    cqr_q_hat: float
    empirical_coverage: float
    pinball_loss_q50: float

    def predict_quantiles(self, features: pd.DataFrame) -> dict[str, float]:
        x = features[self.feature_names]
        raw_q10 = float(self.model_q10.predict(x)[0])
        raw_q50 = float(self.model_q50.predict(x)[0])
        raw_q90 = float(self.model_q90.predict(x)[0])

        q10 = max(0.5, raw_q10 - self.cqr_q_hat)
        q90 = max(q10 + 0.1, raw_q90 + self.cqr_q_hat)
        q50 = min(max(raw_q50, q10), q90)
        return {
            "q10": round(q10, 2),
            "q50": round(q50, 2),
            "q90": round(q90, 2),
        }


def _fit_lgb(x_train: pd.DataFrame, y_train: pd.Series, alpha: float, num_leaves: int, n_estimators: int):
    model = lgb.LGBMRegressor(
        objective="quantile",
        alpha=alpha,
        n_estimators=n_estimators,
        learning_rate=0.06,
        num_leaves=num_leaves,
        min_child_samples=15,
        random_state=42,
        verbose=-1,
    )
    model.fit(x_train, y_train)
    return model


def train_cqr_lgbm(
    df: pd.DataFrame,
    *,
    feature_names: list[str],
    target_col: str,
    model_name: str,
    model_version: str,
    stage: str,
    num_leaves: int = 15,
    n_estimators: int = 80,
) -> CQRQuantileBundle:
    """Train q10/q50/q90 LightGBM models with Split-CQR calibration (target 80% coverage)."""
    n = len(df)
    train_end = int(n * 0.65)
    cal_end = int(n * 0.85)

    train_df = df.iloc[:train_end]
    cal_df = df.iloc[train_end:cal_end]
    test_df = df.iloc[cal_end:]

    x_tr, y_tr = train_df[feature_names], train_df[target_col]
    x_cal, y_cal = cal_df[feature_names], cal_df[target_col].to_numpy()
    x_te, y_te = test_df[feature_names], test_df[target_col].to_numpy()

    m10 = _fit_lgb(x_tr, y_tr, 0.10, num_leaves, n_estimators)
    m50 = _fit_lgb(x_tr, y_tr, 0.50, num_leaves, n_estimators)
    m90 = _fit_lgb(x_tr, y_tr, 0.90, num_leaves, n_estimators)

    # Split CQR conformity scores on calibration split
    cal_lo = m10.predict(x_cal)
    cal_hi = m90.predict(x_cal)
    scores = np.maximum(cal_lo - y_cal, y_cal - cal_hi)
    q_level = min(1.0, (1.0 - 0.20) * (1.0 + 1.0 / max(1, len(scores))))
    q_hat = float(np.quantile(scores, q_level))

    # Backtest evaluation on held-out test split
    te_lo = m10.predict(x_te) - q_hat
    te_med = m50.predict(x_te)
    te_hi = m90.predict(x_te) + q_hat
    coverage = float(np.mean((y_te >= te_lo) & (y_te <= te_hi)))
    pinball_q50 = float(np.mean(np.maximum(0.5 * (y_te - te_med), -0.5 * (y_te - te_med))))

    return CQRQuantileBundle(
        model_name=model_name,
        model_version=model_version,
        stage=stage,
        feature_names=feature_names,
        model_q10=m10,
        model_q50=m50,
        model_q90=m90,
        cqr_q_hat=round(q_hat, 4),
        empirical_coverage=round(coverage, 4),
        pinball_loss_q50=round(pinball_q50, 4),
    )
