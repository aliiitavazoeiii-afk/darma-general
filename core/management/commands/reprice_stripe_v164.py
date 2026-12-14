from django.core.management.base import BaseCommand
from core.stripe_color_price_v164 import backfill

class Command(BaseCommand):
    help = "Reprice existing rahrah-01 sales from 1405/09/15; preview by default"
    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
    def handle(self, *args, **options):
        rows = backfill(apply=options["apply"])
        for row in rows:
            self.stdout.write(str(row))
        self.stdout.write(f"LINES={len(rows)} CHANGED={sum(r['changed'] for r in rows)}")
        self.stdout.write(f"GROSS_DELTA={sum(r['after']-r['before'] for r in rows)}")
        self.stdout.write(f"FEE_DELTA={sum(r['fee_delta'] for r in rows)}")
        self.stdout.write(f"PROFIT_DELTA={sum(r['profit_delta'] for r in rows)}")
        self.stdout.write("V164_APPLIED" if options["apply"] else "V164_PREVIEW_ONLY")
