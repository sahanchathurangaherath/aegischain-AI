from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import BackgroundTasks, FastAPI, Header, Response as FastAPIResponse
import joblib
import pandas as pd
from prometheus_client import Counter, generate_latest
from pydantic import BaseModel, Field
from starlette.responses import Response
import structlog

logger = structlog.get_logger("ml-inference")

MODEL_ARTIFACTS_DIR = Path(os.getenv("MODEL_ARTIFACTS_DIR", "/models"))
TECHNIQUE_TO_CODE = {"PRINT": 0, "HEAT_TRANSFER": 1, "WASH": 2, "EMBROIDERY": 3}

PREDICTIONS_TOTAL = Counter(
    "aegis_ml_predictions_total",
    "Total ML predictions served by model and stage",
    ["model_name", "stage"],
)

SHADOW_LOG: deque[dict[str, Any]] = deque(maxlen=50)
LOADED_MODELS: dict[str, dict[str, Any]] = {}


def load_models(models_dir: Path = MODEL_ARTIFACTS_DIR) -> dict[str, str]:
    """Load trained LightGBM + CQR Champion (Production) and Challenger (Staging) joblib bundles."""
    LOADED_MODELS.clear()
    status_map: dict[str, str] = {}
    for model_name in ("cms_wastage", "ems_turnaround"):
        for stage in ("production", "staging"):
            key = f"{model_name}:{stage}"
            path = models_dir / f"{model_name}_{stage}.joblib"
            if path.exists():
                try:
                    LOADED_MODELS[key] = joblib.load(path)
                    status_map[key] = f"loaded:{LOADED_MODELS[key]['model_version']}"
                except Exception as exc:
                    logger.warning("model_load_failed", key=key, error=str(exc))
                    status_map[key] = "fallback"
            else:
                status_map[key] = "fallback"
    return status_map


def _predict_bundle(bundle: dict[str, Any], row: dict[str, Any]) -> dict[str, float]:
    df = pd.DataFrame([row])[bundle["feature_names"]]
    q_hat = float(bundle["cqr_q_hat"])
    raw_q10 = float(bundle["model_q10"].predict(df)[0])
    raw_q50 = float(bundle["model_q50"].predict(df)[0])
    raw_q90 = float(bundle["model_q90"].predict(df)[0])
    q10 = max(0.5, raw_q10 - q_hat)
    q90 = max(q10 + 0.1, raw_q90 + q_hat)
    q50 = min(max(raw_q50, q10), q90)
    return {"q10": round(q10, 2), "q50": round(q50, 2), "q90": round(q90, 2)}


load_models()

app = FastAPI(
    title="AegisChain — ML Inference Service",
    version="2.0.0",
    openapi_url="/api/v1/ml/openapi.json",
    docs_url="/api/v1/ml/docs",
)


class CMSWastageRequest(BaseModel):
    fabric_code: str = Field(..., min_length=1, examples=["FAB-PIQUE-220GSM"])
    planned_qty: int = Field(..., ge=1, examples=[600])
    marker_efficiency_pct: float = Field(default=84.0, ge=50.0, le=99.0)
    recent_lay_qc_defects: int = Field(default=0, ge=0, examples=[14])
    shade_lot_count: int = Field(default=1, ge=1, le=20, examples=[2])


class CMSWastageResponse(BaseModel):
    fabric_code: str
    model_version: str
    model_source: Literal["lgbm_cqr", "heuristic_fallback"]
    wastage_pct_q10: float
    wastage_pct_q50: float
    wastage_pct_q90: float
    recommended_recut_buffer_pcs: int
    risk_level: Literal["low", "medium", "high"]
    shadow_scheduled: bool = True


class EMSTurnaroundRequest(BaseModel):
    vendor_code: str = Field(..., min_length=1, examples=["VND-PRINTCRAFT"])
    technique: Literal["PRINT", "EMBROIDERY", "WASH", "HEAT_TRANSFER"] = "PRINT"
    bundle_qty: int = Field(..., ge=1, examples=[600])
    vendor_daily_capacity: int = Field(default=1000, ge=50, examples=[500])
    vendor_reliability_score: float = Field(default=92.0, ge=0.0, le=100.0)
    days_until_ex_factory: int = Field(default=7, ge=1, examples=[4])


class EMSTurnaroundResponse(BaseModel):
    vendor_code: str
    model_version: str
    model_source: Literal["lgbm_cqr", "heuristic_fallback"]
    turnaround_days_q10: float
    turnaround_days_q50: float
    turnaround_days_q90: float
    late_return_probability: float
    risk_level: Literal["low", "medium", "high"]
    shadow_scheduled: bool = True


def _record_shadow(
    model_name: str,
    champion_q50: float,
    row: dict[str, Any],
    fallback_challenger_q50: float,
    entity_key: str,
) -> None:
    PREDICTIONS_TOTAL.labels(model_name=model_name, stage="Staging").inc()
    staging_bundle = LOADED_MODELS.get(f"{model_name}:staging")
    if staging_bundle:
        challenger_q50 = _predict_bundle(staging_bundle, row)["q50"]
        challenger_version = staging_bundle["model_version"]
    else:
        challenger_q50 = fallback_challenger_q50
        challenger_version = "heuristic-challenger-v1"

    SHADOW_LOG.appendleft(
        {
            "timestamp": datetime.now(tz=timezone.utc).isoformat(),
            "model_name": model_name,
            "challenger_version": challenger_version,
            "entity": entity_key,
            "champion_q50": round(champion_q50, 2),
            "challenger_q50": round(challenger_q50, 2),
            "delta": round(challenger_q50 - champion_q50, 2),
        }
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "healthy", "service": "ml-inference-service"}


@app.get("/metrics")
async def metrics() -> Response:
    return Response(content=generate_latest(), media_type="text/plain")


@app.get("/api/v1/ml/model-status")
async def model_status() -> dict[str, Any]:
    return {
        "artifacts_dir": str(MODEL_ARTIFACTS_DIR),
        "loaded_models": {
            k: {
                "model_version": v["model_version"],
                "stage": v["stage"],
                "cqr_q_hat": v["cqr_q_hat"],
                "empirical_coverage": v["empirical_coverage"],
            }
            for k, v in LOADED_MODELS.items()
        },
    }


@app.get("/api/v1/ml/shadow-log")
async def shadow_log() -> dict[str, Any]:
    return {"count": len(SHADOW_LOG), "entries": list(SHADOW_LOG)}


@app.post("/api/v1/ml/predict/cms-wastage", response_model=CMSWastageResponse)
async def predict_cms_wastage(
    req: CMSWastageRequest,
    background_tasks: BackgroundTasks,
    response: FastAPIResponse,
    x_correlation_id: str | None = Header(default=None),
) -> CMSWastageResponse:
    if x_correlation_id:
        response.headers["X-Correlation-ID"] = x_correlation_id

    features = {
        "planned_qty": req.planned_qty,
        "marker_efficiency_pct": req.marker_efficiency_pct,
        "recent_lay_qc_defects": req.recent_lay_qc_defects,
        "shade_lot_count": req.shade_lot_count,
    }
    prod = LOADED_MODELS.get("cms_wastage:production")
    if prod:
        q = _predict_bundle(prod, features)
        q10, q50, q90 = q["q10"], q["q50"], q["q90"]
        version = prod["model_version"]
        source: Literal["lgbm_cqr", "heuristic_fallback"] = "lgbm_cqr"
    else:
        base_waste = max(1.5, (100.0 - req.marker_efficiency_pct) * 0.25)
        defect_penalty = min(8.0, req.recent_lay_qc_defects * 0.22)
        shade_penalty = (req.shade_lot_count - 1) * 0.65
        q50 = round(base_waste + defect_penalty + shade_penalty, 2)
        q10 = round(max(1.0, q50 * 0.72), 2)
        q90 = round(q50 * 1.38, 2)
        version = "cms-wastage-fallback-v1"
        source = "heuristic_fallback"

    recut_buffer = max(5, int(round(req.planned_qty * (q90 / 100.0))))
    risk: Literal["low", "medium", "high"] = "high" if q90 >= 10.0 else ("medium" if q90 >= 6.0 else "low")

    PREDICTIONS_TOTAL.labels(model_name="cms_wastage", stage="Production").inc()
    background_tasks.add_task(_record_shadow, "cms_wastage", q50, features, q50 * 0.96 + 0.15, req.fabric_code)

    return CMSWastageResponse(
        fabric_code=req.fabric_code,
        model_version=version,
        model_source=source,
        wastage_pct_q10=q10,
        wastage_pct_q50=q50,
        wastage_pct_q90=q90,
        recommended_recut_buffer_pcs=recut_buffer,
        risk_level=risk,
    )


@app.post("/api/v1/ml/predict/ems-turnaround", response_model=EMSTurnaroundResponse)
async def predict_ems_turnaround(
    req: EMSTurnaroundRequest,
    background_tasks: BackgroundTasks,
    response: FastAPIResponse,
    x_correlation_id: str | None = Header(default=None),
) -> EMSTurnaroundResponse:
    if x_correlation_id:
        response.headers["X-Correlation-ID"] = x_correlation_id

    features = {
        "technique_code": TECHNIQUE_TO_CODE[req.technique],
        "bundle_qty": req.bundle_qty,
        "vendor_daily_capacity": req.vendor_daily_capacity,
        "vendor_reliability_score": req.vendor_reliability_score,
        "days_until_ex_factory": req.days_until_ex_factory,
    }
    prod = LOADED_MODELS.get("ems_turnaround:production")
    if prod:
        q = _predict_bundle(prod, features)
        q10, q50, q90 = q["q10"], q["q50"], q["q90"]
        version = prod["model_version"]
        source: Literal["lgbm_cqr", "heuristic_fallback"] = "lgbm_cqr"
    else:
        tech_factor = {"PRINT": 1.0, "HEAT_TRANSFER": 0.9, "WASH": 1.25, "EMBROIDERY": 1.4}[req.technique]
        load_days = (req.bundle_qty / req.vendor_daily_capacity) * tech_factor
        reliability_penalty = max(0.0, (100.0 - req.vendor_reliability_score) / 20.0)
        q50 = round(max(1.0, 1.2 + load_days + reliability_penalty), 2)
        q10 = round(max(0.8, q50 * 0.75), 2)
        q90 = round(q50 * 1.45, 2)
        version = "ems-turnaround-fallback-v1"
        source = "heuristic_fallback"

    late_prob = min(0.99, max(0.02, round((q90 - req.days_until_ex_factory + 1.5) / 4.0, 2)))
    risk: Literal["low", "medium", "high"] = (
        "high" if q90 > req.days_until_ex_factory else ("medium" if q50 >= req.days_until_ex_factory * 0.75 else "low")
    )

    PREDICTIONS_TOTAL.labels(model_name="ems_turnaround", stage="Production").inc()
    background_tasks.add_task(_record_shadow, "ems_turnaround", q50, features, q50 * 1.04, req.vendor_code)

    return EMSTurnaroundResponse(
        vendor_code=req.vendor_code,
        model_version=version,
        model_source=source,
        turnaround_days_q10=q10,
        turnaround_days_q50=q50,
        turnaround_days_q90=q90,
        late_return_probability=late_prob,
        risk_level=risk,
    )
