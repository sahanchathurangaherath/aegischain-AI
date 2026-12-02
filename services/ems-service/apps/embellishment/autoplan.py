from __future__ import annotations

from typing import Any

from django.db.models import Sum

from apps.embellishment.models import EMSVendor, SupplierWIPBundle


def compute_ems_autoplan(
    *,
    technique: str,
    total_qty: int,
    target_days: int,
) -> dict[str, Any]:
    vendors = list(
        EMSVendor.objects.filter(technique=technique).order_by("-reliability_score", "-daily_capacity_pcs")
    )

    remaining = total_qty
    allocations: list[dict[str, Any]] = []

    for v in vendors:
        if remaining <= 0:
            break
        wip_agg = SupplierWIPBundle.objects.filter(
            vendor=v,
            status__in=[SupplierWIPBundle.Status.AWAITING_INTAKE, SupplierWIPBundle.Status.IN_VENDOR_WIP],
        ).aggregate(total=Sum("quantity"))
        current_wip = int(wip_agg["total"] or 0)
        window_capacity = v.daily_capacity_pcs * target_days
        free_capacity = max(0, window_capacity - current_wip)
        if free_capacity <= 0:
            continue

        assign_qty = min(remaining, free_capacity)
        est_days = round((current_wip + assign_qty) / max(1, v.daily_capacity_pcs), 2)
        allocations.append(
            {
                "vendor_id": str(v.id),
                "vendor_code": v.vendor_code,
                "vendor_name": v.name,
                "reliability_score": v.reliability_score,
                "current_wip_pcs": current_wip,
                "allocated_qty": assign_qty,
                "estimated_turnaround_days": est_days,
                "utilization_pct": round(((current_wip + assign_qty) / max(1, window_capacity)) * 100.0, 1),
            }
        )
        remaining -= assign_qty

    return {
        "technique": technique,
        "requested_qty": total_qty,
        "target_days": target_days,
        "allocated_qty": total_qty - remaining,
        "unallocated_qty": remaining,
        "capacity_exceeded": remaining > 0,
        "allocations": allocations,
    }
