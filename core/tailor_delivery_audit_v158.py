"""History only: write one snapshot in the caller's existing atomic transaction."""
from decimal import Decimal
from django.utils import timezone
from .models import TailorDeliveryHistory, MaterialReportFabricTransfer

def record(*, source, reference, event, kind, material_key, color, before, after,
           variant="", unit="کیلو", code="", previous_code="", note="", previous_note="",
           business_date=None):
    before, after = Decimal(before), Decimal(after)
    if event == "edit" and before == after and note == previous_note and code == previous_code:
        return
    return TailorDeliveryHistory.objects.create(
        source=source, reference=reference, event=event, kind=kind,
        material_key=material_key, color=color, variant=variant, unit=unit,
        before_qty=before, after_qty=after, delta=after-before, fabric_code=code[:160],
        previous_code=previous_code[:160], note=note or "", previous_note=previous_note or "",
        business_date=business_date or timezone.localdate(), recorded_at=timezone.now())

def manual(row, before, after, event, *, previous_note="", note=None):
    return record(source="manual", reference=f"material-stock:{row.pk}", event=event,
        kind=row.kind, material_key=row.material_key, color=row.title,
        before=before, after=after, variant=row.variant, unit=row.unit,
        note=row.note if note is None else note, previous_note=previous_note)

def elastic_group(key, title, variant, before, after, event):
    return record(source="manual", reference=f"elastic:{key}:{variant}", event=event,
        kind="elastic", material_key=key, color=title, variant=variant,
        before=before, after=after)

def sheet_snapshot(block):
    return {row.pk: (row.material_key, row.source.title, row.source.unit, row.quantity)
            for row in MaterialReportFabricTransfer.objects.filter(block=block).select_related("source")}

def sheet_changes(block, before, after):
    for pk in sorted(set(before) | set(after)):
        key, color, unit, _ = after.get(pk, before.get(pk))
        old = before[pk][3] if pk in before else Decimal(0)
        new = after[pk][3] if pk in after else Decimal(0)
        ref = f"sheet:{block.pk}:allocation:{pk}"
        prev = TailorDeliveryHistory.objects.filter(reference=ref).first()
        raw = (block.input_data or {}).get(key) or {}
        code = str(raw.get("fabric_code") or "")[:160] if isinstance(raw, dict) else ""
        note = block.note or ""
        previous_code = prev.fabric_code if prev else code
        previous_note = prev.note if prev else note
        # A repeated unchanged sheet save never creates an event.
        if old == new and code == previous_code and note == previous_note:
            if not prev or prev.business_date == block.date:
                continue
            event = "date_edit"
        else:
            event = "delivery" if pk not in before else "delete" if pk not in after else "edit"
        record(source="sheet", reference=ref, event=event, kind="fabric",
               material_key=key, color=color, unit=unit, before=old, after=new,
               code=code, previous_code=previous_code, note=note, previous_note=previous_note,
               business_date=block.date)
