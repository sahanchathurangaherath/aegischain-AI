from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from django.db import transaction

from apps.cutting.models import CostComparison, CutOrder, FabricRoll, LaySheet
from apps.cutting.services.sequencing_engine import simulate_cut_order


def _resolve_rate(cut_order: CutOrder, override_rate: Decimal | None = None) -> tuple[Decimal, str, str]:
    if override_rate is not None:
        return Decimal(str(override_rate)), "USD", "override"
    roll_with_rate = (
        FabricRoll.objects.filter(
            tenant_id=cut_order.tenant_id,
            fabric_code=cut_order.fabric_code,
            cost_rate__isnull=False,
        )
        .order_by("roll_code")
        .first()
    )
    if roll_with_rate and roll_with_rate.cost_rate is not None:
        return Decimal(roll_with_rate.cost_rate), roll_with_rate.cost_currency or "USD", "roll"
    return Decimal("0.0000"), "USD", "none"


def _totals(sim_results) -> tuple[Decimal, Decimal]:
    used = sum((line.qty_m for _, res in sim_results for line in res.lines), Decimal("0.0000"))
    unusable = sum((line.unusable_qty_m for _, res in sim_results for line in res.lines), Decimal("0.0000"))
    return used.quantize(Decimal("0.0001")), unusable.quantize(Decimal("0.0001"))


@transaction.atomic
def compute_cost_comparison(
    cut_order: CutOrder,
    *,
    user_id: UUID | None = None,
    cost_rate: Decimal | None = None,
    priority: list[str] | None = None,
    allow_swap: bool = False,
) -> CostComparison:
    """Compare worst-case (max waste) vs optimized (min waste) on identical pool state."""
    rate, currency, rate_source = _resolve_rate(cut_order, override_rate=cost_rate)

    opt_results = simulate_cut_order(cut_order, objective="min", priority=priority, allow_swap=allow_swap)
    worst_results = simulate_cut_order(cut_order, objective="max", priority=priority, allow_swap=allow_swap)

    opt_used, opt_unusable = _totals(opt_results)
    worst_used, worst_unusable = _totals(worst_results)

    opt_total = opt_used + opt_unusable
    worst_total = worst_used + worst_unusable

    opt_cost = (opt_total * rate).quantize(Decimal("0.0001"))
    worst_cost = (worst_total * rate).quantize(Decimal("0.0001"))

    saving_qty = max(worst_total - opt_total, Decimal("0.0000"))
    saving_amount = max(worst_cost - opt_cost, Decimal("0.0000")).quantize(Decimal("0.0001"))
    saving_pct = (
        ((saving_qty / worst_total) * Decimal("100")).quantize(Decimal("0.01"))
        if worst_total > Decimal("0")
        else Decimal("0.00")
    )

    active_sheet_ids = [
        str(pk)
        for pk in LaySheet.objects.filter(cut_order=cut_order, is_active_version=True).values_list("id", flat=True)
    ]

    return CostComparison.objects.create(
        tenant_id=cut_order.tenant_id,
        branch_id=cut_order.branch_id,
        created_by=user_id,
        cut_order=cut_order,
        worst_used_qty_m=worst_used,
        worst_unusable_qty_m=worst_unusable,
        worst_cost=worst_cost,
        optimized_used_qty_m=opt_used,
        optimized_unusable_qty_m=opt_unusable,
        optimized_cost=opt_cost,
        saving_amount=saving_amount,
        saving_percent=saving_pct,
        currency=currency,
        rate_source=rate_source,
        detail={
            "rate": str(rate),
            "saving_qty_m": str(saving_qty.quantize(Decimal("0.0001"))),
            "optimized_unusable_m": str(opt_unusable),
            "worst_unusable_m": str(worst_unusable),
        },
        optimized_sheet_ids=active_sheet_ids,
    )
