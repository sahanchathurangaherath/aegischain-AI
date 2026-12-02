from __future__ import annotations

import asyncio

import httpx

from app import SHADOW_LOG, app


async def _post(path: str, payload: dict) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, json=payload, headers={"X-Correlation-ID": "ml-corr-1"})


def test_cms_and_ems_predictions_return_ordered_quantiles_and_shadow_log() -> None:
    SHADOW_LOG.clear()
    r1 = asyncio.run(
        _post(
            "/api/v1/ml/predict/cms-wastage",
            {
                "fabric_code": "FAB-PIQUE-220GSM",
                "planned_qty": 600,
                "marker_efficiency_pct": 82.5,
                "recent_lay_qc_defects": 12,
                "shade_lot_count": 2,
            },
        )
    )
    assert r1.status_code == 200
    assert r1.headers.get("X-Correlation-ID") == "ml-corr-1"
    w = r1.json()
    assert w["wastage_pct_q10"] <= w["wastage_pct_q50"] <= w["wastage_pct_q90"]

    r2 = asyncio.run(
        _post(
            "/api/v1/ml/predict/ems-turnaround",
            {
                "vendor_code": "VND-PRINTCRAFT",
                "technique": "EMBROIDERY",
                "bundle_qty": 600,
                "vendor_daily_capacity": 400,
                "vendor_reliability_score": 84.0,
                "days_until_ex_factory": 4,
            },
        )
    )
    assert r2.status_code == 200
    t = r2.json()
    assert t["turnaround_days_q10"] <= t["turnaround_days_q50"] <= t["turnaround_days_q90"]
    assert len(SHADOW_LOG) >= 2
