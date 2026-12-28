from django.core.management.base import BaseCommand
from core.assistant_v176 import build, STAMP


class Command(BaseCommand):
    help = "Run daily Darma planning checks; no changes to business data."

    def handle(self, *args, **opts):
        data = build()
        summary = f"{data['today_j']} colors={len(data['risks'])} elastic={len(data['alerts'])}"
        STAMP.parent.mkdir(mode=0o700, exist_ok=True)
        STAMP.write_text(summary)
        self.stdout.write(summary)
