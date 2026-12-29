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
                if view=='urgent':
                    if 'ناموجودها' not in html or any(r['office']>0 for r in data['visible']):
                        raise ValueError('out of stock filter')
                    for row in data['visible']:
                        source='خورشید' if row['warehouse']>0 else ('خانه' if row['home']>0 else '')
                        if row['source']!=source or (source and 'انتقال از '+source not in html):
                            raise ValueError('transfer source')
                self.stdout.write('ASSISTANT OK days=%d rows=%d' % (days,len(data['visible'])))
