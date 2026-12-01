from __future__ import annotations

from decimal import Decimal
from typing import Any

from apps.cutting.models import FabricRoll


def _build_scenario(name: str, rolls: list[FabricRoll], required_m: Decimal) -> dict[str, Any] | None:
    selected: list[dict[str, Any]] = []
    allocated = Decimal("0.00")
    for r in rolls:
        if allocated >= required_m:
            break
        if r.available_length_m <= Decimal("0.00"):
            continue
        selected.append(
            {
                "roll_id": str(r.id),
                "roll_code": r.roll_code,
                "shade_group": r.shade_group,
                "cuttable_width_mm": r.cuttable_width_mm,
                "available_length_m": str(r.available_length_m),
            }
        )
        allocated += r.available_length_m

    if allocated < required_m:
        return None

    end_bit = (allocated - required_m).quantize(Decimal("0.01"))
    return {
        "scenario_name": name,
        "roll_count": len(selected),
        "total_allocated_m": str(allocated.quantize(Decimal("0.01"))),
        "expected_end_bit_m": str(end_bit),
        "rolls": selected,
    }


def generate_rsms_scenarios(
    *,
    fabric_code: str,
    required_length_m: Decimal,
    min_width_mm: int = 1450,
    shade_group: str | None = None,
) -> list[dict[str, Any]]:
    qs = FabricRoll.objects.filter(
        fabric_code=fabric_code,
        status=FabricRoll.Status.AVAILABLE,
        cuttable_width_mm__gte=min_width_mm,
        available_length_m__gt=Decimal("0.00"),
    )
    if shade_group:
        qs = qs.filter(shade_group=shade_group)

    rolls = list(qs)
    if not rolls:
        return []

    scenarios: list[dict[str, Any]] = []

    by_longest = sorted(rolls, key=lambda r: r.available_length_m, reverse=True)
    s1 = _build_scenario("fewest_rolls", by_longest, required_length_m)
    if s1:
        scenarios.append(s1)

    by_smallest = sorted(rolls, key=lambda r: r.available_length_m)
    s2 = _build_scenario("min_end_bit", by_smallest, required_length_m)
    if s2 and (not s1 or s2["rolls"] != s1["rolls"]):
        scenarios.append(s2)

    scenarios.sort(key=lambda s: (Decimal(s["expected_end_bit_m"]), s["roll_count"]))
    return scenarios
