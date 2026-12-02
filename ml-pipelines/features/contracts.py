from __future__ import annotations

import pandas as pd
import pandera as pa
from pandera import Check, Column, DataFrameSchema


class DataContractViolation(ValueError):
    """Raised when an ML training or scoring DataFrame violates its Pandera contract."""


CMS_WASTAGE_SCHEMA = DataFrameSchema(
    {
        "planned_qty": Column(int, Check.ge(1)),
        "marker_efficiency_pct": Column(float, Check.in_range(50.0, 99.5)),
        "recent_lay_qc_defects": Column(int, Check.ge(0)),
        "shade_lot_count": Column(int, Check.in_range(1, 20)),
        "wastage_pct": Column(float, Check.in_range(0.0, 50.0), required=False),
    },
    strict=False,
)

EMS_TURNAROUND_SCHEMA = DataFrameSchema(
    {
        "technique_code": Column(int, Check.in_range(0, 3)),
        "bundle_qty": Column(int, Check.ge(1)),
        "vendor_daily_capacity": Column(int, Check.ge(50)),
        "vendor_reliability_score": Column(float, Check.in_range(0.0, 100.0)),
        "days_until_ex_factory": Column(int, Check.ge(1)),
        "turnaround_days": Column(float, Check.in_range(0.1, 60.0), required=False),
    },
    strict=False,
)


def validate_cms_frame(df: pd.DataFrame) -> pd.DataFrame:
    try:
        return CMS_WASTAGE_SCHEMA.validate(df, lazy=True)
    except pa.errors.SchemaErrors as exc:
        raise DataContractViolation(f"CMS wastage contract violation: {exc}") from exc


def validate_ems_frame(df: pd.DataFrame) -> pd.DataFrame:
    try:
        return EMS_TURNAROUND_SCHEMA.validate(df, lazy=True)
    except pa.errors.SchemaErrors as exc:
        raise DataContractViolation(f"EMS turnaround contract violation: {exc}") from exc
