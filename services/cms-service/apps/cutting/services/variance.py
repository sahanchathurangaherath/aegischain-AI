from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from django.db import transaction

from apps.cutting.models import (
    CutOrder,
    FabricRoll,
    LayExecution,
    LaySheet,
    ReoptimizationRun,
    RollLedger,
    VarianceRecord,
)
from apps.cutting.services.sequencing_engine import generate_for_cut_order, simulate_cut_order


@transaction.atomic
def apply_variance(execution: LayExecution, *, user_id: UUID | None = None) -> list[VarianceRecord]:
    """
    Derive actual roll lengths from actual_ply_count * marker_length + leftover,
    persist VarianceRecords, update roll real_length_m, and append ACTUAL ledger entries.
    """
    sheet = execution.lay_sheet
    cut = sheet.cut
    actual_ply = Decimal(execution.actual_ply_count)
    leftover = Decimal(execution.leftover_balance_length_m)
    marker_length = Decimal(cut.marker_length_m)
    derived_total = (actual_ply * marker_length + leftover).quantize(Decimal("0.0001"))

    lines = list(sheet.lines.select_related("roll").order_by("sequence_no"))
    planned_total = sum((Decimal(line.qty_m) for line in lines), Decimal("0.0000"))

    roll_ids = sorted({line.roll_id for line in lines})
    locked_rolls = {
        r.id: r
        for r in FabricRoll.objects.select_for_update().filter(id__in=roll_ids).order_by("id")
    }

    records: list[VarianceRecord] = []
    for line in lines:
        share = (
            ((Decimal(line.qty_m) / planned_total) * derived_total).quantize(Decimal("0.0001"))
            if planned_total > Decimal("0")
            else Decimal("0.0000")
        )
        roll = locked_rolls[line.roll_id]
        tag = Decimal(roll.tag_length_m)
        variance = (share - tag).quantize(Decimal("0.0001"))
        pct = ((variance / tag) * Decimal("100")).quantize(Decimal("0.01")) if tag > Decimal("0") else Decimal("0.00")

        rec = VarianceRecord.objects.create(
            tenant_id=sheet.tenant_id,
            branch_id=sheet.branch_id,
            created_by=user_id,
            roll=roll,
            lay_sheet=sheet,
            tag_length_m=tag,
            derived_actual_length_m=share,
            variance_m=variance,
            variance_percent=pct,
        )
        records.append(rec)

        roll.real_length_m = share
        roll.recalculate_available()
        roll.version += 1
        roll.updated_by = user_id
        roll.save(update_fields=["real_length_m", "available_length_m", "version", "updated_by", "updated_at"])

        RollLedger.objects.create(
            tenant_id=sheet.tenant_id,
            branch_id=sheet.branch_id,
            created_by=user_id,
            roll=roll,
            entry_type=RollLedger.EntryType.ACTUAL,
            delta_length_m=variance,
            planned_qty_m=Decimal(line.qty_m),
            actual_qty_m=share,
            variance_m=variance,
            balance_after_m=roll.available_length_m,
            reference_no=f"{sheet.cut_order.cut_order_no}-C{sheet.cut_no}-V{sheet.version_no}",
            notes=f"Actual capture: {execution.actual_ply_count} plies, leftover {leftover}m",
        )

    return records


def _snapshot_plan(cut_order: CutOrder) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = []
    sheets = LaySheet.objects.filter(cut_order=cut_order, is_active_version=True).prefetch_related("lines__roll")
    for sheet in sheets.order_by("cut_no"):
        data.append(
            {
                "lay_sheet_id": str(sheet.id),
                "cut_no": sheet.cut_no,
                "version_no": sheet.version_no,
                "status": sheet.status,
                "ply_count": sheet.cut.ply_count,
                "lines": [
                    {
                        "roll_id": str(line.roll_id),
                        "roll_code": line.roll.roll_code,
                        "ply_count": line.ply_count,
                        "qty_m": str(line.qty_m),
                        "locked": line.locked,
                    }
                    for line in sheet.lines.all()
                ],
            }
        )
    return data


@transaction.atomic
def prepare_reoptimization(
    cut_order: CutOrder,
    *,
    user_id: UUID | None = None,
    persist: bool = False,
) -> dict[str, Any] | ReoptimizationRun:
    """Preview or persist a DRAFT ReoptimizationRun for remaining PLANNED lays."""
    active_sheets = list(
        LaySheet.objects.filter(cut_order=cut_order, is_active_version=True).prefetch_related("lines")
    )
    planned_cut_ids = [s.cut_id for s in active_sheets if s.status == LaySheet.Status.PLANNED]
    locked_roll_ids = {
        line.roll_id
        for s in active_sheets
        for line in s.lines.all()
        if line.locked or s.status != LaySheet.Status.PLANNED
    }

    before_snap = _snapshot_plan(cut_order)

    if not persist:
        sim = simulate_cut_order(cut_order, objective="min", locked_ids=locked_roll_ids, cut_ids=planned_cut_ids)
        projected_unusable = sum((res.unusable_m for _, res in sim), Decimal("0.0000"))
        return {
            "cut_order_no": cut_order.cut_order_no,
            "planned_cuts_count": len(planned_cut_ids),
            "locked_roll_ids": [str(rid) for rid in sorted(locked_roll_ids)],
            "projected_unusable_m": str(projected_unusable.quantize(Decimal("0.0001"))),
            "before_snapshot": before_snap,
        }

    run = ReoptimizationRun.objects.create(
        tenant_id=cut_order.tenant_id,
        branch_id=cut_order.branch_id,
        created_by=user_id,
        cut_order=cut_order,
        status=ReoptimizationRun.Status.DRAFT,
        rolls_locked=[str(rid) for rid in sorted(locked_roll_ids)],
        before_snapshot=before_snap,
    )
    new_sheets = generate_for_cut_order(
        cut_order,
        user_id=user_id,
        locked_ids=locked_roll_ids,
        cut_ids=planned_cut_ids,
        reopt_run=run,
    )
    projected_unusable = sum(
        (Decimal(line.unusable_qty_m) for s in new_sheets for line in s.lines.all()),
        Decimal("0.0000"),
    )
    run.after_snapshot = _snapshot_plan(cut_order)
    run.projected_unusable_m = projected_unusable.quantize(Decimal("0.0001"))
    run.save(update_fields=["after_snapshot", "projected_unusable_m", "updated_at"])
    return run


@transaction.atomic
def discard_reoptimization(run: ReoptimizationRun, *, user_id: UUID | None = None) -> ReoptimizationRun:
    """Void draft sheets created by `run` and restore previous active versions."""
    for sheet in LaySheet.objects.filter(reoptimization_run=run):
        previous = (
            LaySheet.objects.filter(cut=sheet.cut, version_no=sheet.version_no - 1)
            .exclude(id=sheet.id)
            .first()
        )
        sheet.is_active_version = False
        sheet.status = LaySheet.Status.VOID
        sheet.save(update_fields=["is_active_version", "status", "updated_at"])
        if previous:
            previous.is_active_version = True
            if previous.status == LaySheet.Status.VOID:
                previous.status = LaySheet.Status.PLANNED
            previous.save(update_fields=["is_active_version", "status", "updated_at"])

    run.status = ReoptimizationRun.Status.DISCARDED
    run.updated_by = user_id
    run.save(update_fields=["status", "updated_by", "updated_at"])
    return run
