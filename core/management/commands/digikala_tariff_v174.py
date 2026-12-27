"""Preview and explicitly activate the date-effective Digikala tariff.

No inventory operations, no cost/price snapshots regenerated, no sale imports.
Run in a maintenance window, with a verified backup, before --apply.
"""
from collections import defaultdict
from copy import deepcopy
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core.finance import (
    DIGIKALA_TARIFF_V174_FROM, digikala_tariff_v174_start,
    digikala_fee_for_unit, sale_line_metrics, _setting,
)
from core.digikala_five_pack_v155 import applies_to as promo_applies
from core.models import Account, AccountEntry, AppSetting, SaleDay, SaleLine, SaleSnapshot


class Command(BaseCommand):
    help = "Preview (default) or apply the V174 tariff from an explicit Gregorian date."

    def add_arguments(self, parser):
        parser.add_argument("--from-date", required=True, help="YYYY-MM-DD, inclusive")
        parser.add_argument("--apply", action="store_true", help="Write the approved fee-only changes")

    @transaction.atomic
    def handle(self, *args, **opts):
        try:
            start = date.fromisoformat(opts["from_date"])
        except ValueError as exc:
            raise CommandError("Use a Gregorian date YYYY-MM-DD") from exc
        apply = opts["apply"]
        current = digikala_tariff_v174_start()
        if current is not None and current != start:
            raise CommandError(f"Tariff already active from {current}; refusing to change that date.")
        self.stdout.write(f"MODE={'APPLY' if apply else 'PREVIEW'} FROM={start} CURRENT={current}")
        for key, default in (("digikala_commission_percent",24),("digikala_processing_percent",7),
                             ("digikala_processing_floor",36000),("digikala_floor_taxable_part",18000),
                             ("digikala_vat_percent",10)):
            self.stdout.write(f"OLD {key}={_setting(key,default)}")
        if current == start:
            self.stdout.write("ALREADY_ACTIVE: no writes")
            return
        if apply:
            # Same lock order as sale editing; stop writes to sales during activation.
            list(SaleDay.objects.select_for_update().filter(date__gte=start).order_by("pk").values_list("pk", flat=True))
        lines = SaleLine.objects.filter(day__date__gte=start, quantity__gt=0).select_related(
            "day", "product_size__product__brand", "product_size__size").order_by("pk")
        if apply:
            lines = lines.select_for_update(of=("self",))
        changes, blockers, manual_ids = [], [], []
        totals = defaultdict(lambda: [0,0,0,0])
        for line in lines:
            before = sale_line_metrics(line)
            snap = SaleSnapshot.objects.filter(sale_line=line).first()
            product = line.product_size.product
            pack_qty = int((snap.pack_qty if snap else 0) or product.pack_qty or 0)
            promo = promo_applies(line.day.date, pack_qty)
            data = deepcopy(line.report_edit_data or {})
            colors = data.get("colors") or {}
            def fee(price):
                return digikala_fee_for_unit(price, line.day.date, product_code=product.code,
                       brand_name=product.brand.name, pack_qty=pack_qty, new_tariff=True)
            if data.get("manual"):
                # Explicit manual adjustments stay frozen; never silently alter a fallback.
                manual_ids.append(line.pk)
                if promo or (not colors and not (snap and snap.digikala_fee_unit)):
                    blockers.append(f"MANUAL_DYNAMIC sale={line.pk} requires review")
                continue
            unit_fee = fee(line.sale_price)
            if colors:
                for color in colors.values():
                    color["fee"] = fee(int(color["price"]))
                new_fee = sum(int(c["quantity"])*int(c["fee"]) for c in colors.values())
            else:
                new_fee = int(line.quantity)*unit_fee
            difference = new_fee - int(before["digikala_fee"])
            row = totals[line.day.date]
            row[0] += 1; row[1] += int(line.quantity); row[2] += difference; row[3] += bool(difference)
            if not difference:
                # A color composition can have equal aggregate fee but different fee by color.
                if colors and data != (line.report_edit_data or {}):
                    changes.append((line, before, snap, unit_fee, data, None, new_fee))
                elif snap and snap.digikala_fee_unit != unit_fee:
                    changes.append((line, before, snap, unit_fee, data, None, new_fee))
                continue
            reference = f"sale:{line.pk}:digikala"
            entries = AccountEntry.objects.filter(account__key=Account.DIGIKALA, reference=reference)
            if apply:
                entries = entries.select_for_update(of=("self",))
            entries = list(entries)
            old_net = int(before["gross"])-int(before["digikala_fee"])
            if len(entries) != 1 or entries[0].entry_type != "sale" or entries[0].delta != old_net or entries[0].date != line.day.date:
                blockers.append(f"LEDGER sale={line.pk} date={line.day.date} expected={old_net} entries={[(e.pk,e.delta) for e in entries]}")
                continue
            changes.append((line, before, snap, unit_fee, data, entries[0], new_fee))
        for day, (rows,packs,delta,changed) in sorted(totals.items()):
            self.stdout.write(f"{day} rows={rows} packs={packs} changed={changed} fee_delta={delta:+d} profit_delta={-delta:+d}")
        self.stdout.write(f"TOTAL fee_delta={sum(v[2] for v in totals.values()):+d} changed_rows={sum(v[3] for v in totals.values())} manual_skipped={manual_ids}")
        for item in blockers:
            self.stdout.write(f"BLOCKER {item}")
        if blockers:
            raise CommandError("Review blockers before activation; no data changed.")
        if not apply:
            self.stdout.write("PREVIEW_ONLY: no data changed")
            return
        AppSetting.objects.create(key=DIGIKALA_TARIFF_V174_FROM, value=start.isoformat(),
                                  label="تاریخ شروع تعرفه دیجی‌کالا V174")
        for line, before, snap, unit_fee, data, entry, new_fee in changes:
            if snap and snap.digikala_fee_unit != unit_fee:
                SaleSnapshot.objects.filter(pk=snap.pk).update(digikala_fee_unit=unit_fee)
            if data != (line.report_edit_data or {}):
                SaleLine.objects.filter(pk=line.pk).update(report_edit_data=data)
            fresh = SaleLine.objects.get(pk=line.pk)
            after = sale_line_metrics(fresh)
            if (after["digikala_fee"] != new_fee or
                any(after[k] != before[k] for k in ("gross", "cogs", "shorts", "packs")) or
                after["profit"] != before["profit"] + before["digikala_fee"] - new_fee):
                raise CommandError(f"Finance invariants failed for sale {line.pk}; rolling back.")
            if entry:
                AccountEntry.objects.filter(pk=entry.pk).update(delta=after["gross"]-new_fee)
        self.stdout.write(self.style.SUCCESS(f"TARIFF_V174_ACTIVE {start}; updated_rows={len(changes)}"))
