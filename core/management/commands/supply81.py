import json
from django.core.management.base import BaseCommand, CommandError
from core.supply_v81 import collect


class Command(BaseCommand):
    help = 'Read Digikala availability and commitments without printing raw responses.'

    def add_arguments(self, parser):
        parser.add_argument('--probe', action='store_true')

    def handle(self, *args, **options):
        try:
            status = collect(options['probe'])
        except BlockingIOError:
            raise CommandError('Sync already running')
        self.stdout.write(json.dumps(status, ensure_ascii=False))
