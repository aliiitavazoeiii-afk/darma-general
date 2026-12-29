from django.core.management.base import BaseCommand
from django.template.loader import render_to_string
from django.db import connection, transaction
from core.assistant_v176 import build

class Command(BaseCommand):
    def handle(self,*args,**kwargs):
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
            for days,view in ((3,'urgent'),(4,'all')):
                data=build(days=days,view=view)
                html=render_to_string('core/assistant_v176.html', data)
                if data['days']!=days or 'دستیار دارما' not in html or any(len(r['rail'])!=days+1 for r in data['visible']):
                    raise ValueError('forecast render')
                self.stdout.write('ASSISTANT OK days=%d rows=%d' % (days,len(data['visible'])))
