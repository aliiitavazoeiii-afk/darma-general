from datetime import datetime
import fcntl
import os
from django.core.management.base import BaseCommand
from core.assistant_orders179 import catalog, collect, inputs, recipe, TZ, FILE
from core.assistant_v176 import sales
from core.digikala_zero_guard_v65 import get_variant_rows
from core.digikala_zero_guard_v68 import _live_variant_data, deactivate_variant, write_enabled
from core.forecast179 import eligible, estimate, reasons, timeline
from core.supply_v81 import ROOT, save, read, error_label

GUARD='assistant-guard179.json'

def index(today,rates):
    stock,booked,snap=inputs(today)
    rows=timeline(stock,rates,booked,3,'both')
    for cell in rows:
        loc=stock.get((cell['color'],cell['size']),{})
        cell['known']=('office' in loc and 'khorshid' in loc)
    return {(r['color'],r['size']):r for r in rows},snap

def safe(snap,today):
    return (snap.get('ok') and snap['split'] and not snap['unknown'] and not snap['skipped']
            and not snap['overlap'] and today==datetime.now(TZ).date()
            and (datetime.now(TZ)-datetime.fromisoformat(snap['stamp'])).total_seconds()<300)

class Command(BaseCommand):
    help='Refresh commitments. Seller writes require explicit policy, allowlist and write switch.'
    def handle(self,*args,**kwargs):
        ROOT.mkdir(parents=True,exist_ok=True)
        with (ROOT/'assistant179.lock').open('a') as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                return
            try:
                snap=collect()
                save(FILE,snap)
                self.stdout.write('DK orders %s unknown=%s unmatched=%s' % (snap['totals'],snap['unknown'],snap['skipped']))
            except Exception as exc:
                save(FILE,{})
                self.stderr.write('DK orders unavailable: '+error_label(exc))
                return
            now=datetime.now(TZ)
            prev=read(GUARD)
            if prev.get('stamp') and 0 <= (now-datetime.fromisoformat(prev['stamp'])).total_seconds()<3500:
                return
            policy=os.getenv('DARMA_ASSISTANT_POLICY','preview')
            allowed=set(os.getenv('DARMA_ASSISTANT_VARIANTS','').split(','))
            live=policy in ('confirmed','forecast') and write_enabled() and bool(allowed-{''})
            report=dict(stamp=now.isoformat(),time=now.strftime('%Y-%m-%d %H:%M'),items=[],live=live,
                        history=prev.get('history',[])[:20],blocked=True)
            try:
                today=now.date()
                rates,count=estimate(sales(today)[1],today)
                products=catalog()
                stream=get_variant_rows(force=True)
                cells,snap=index(today,rates)
                report['blocked']=not safe(snap,today) or (policy=='forecast' and count<28)
                seen=set()
                for row in stream:
                    if not eligible(row):
                        continue
                    vid=int(row['id'])
                    if vid in seen:
                        raise ValueError('duplicate')
                    seen.add(vid)
                    try:
                        m=recipe(row,products)
                    except (ValueError,KeyError):
                        continue
                    if not m:
                        continue
                    ps,parts=m
                    why=reasons(parts,cells,'forecast' if policy=='preview' else policy)
                    if why:
                        report['items'].append(dict(vid=vid,code=ps.product.code,size=ps.size.name,
                            ps=ps.pk,colors=why))
                for item in report['items']:
                    vid=item['vid']
                    if not live or report['blocked'] or str(vid) not in allowed:
                        continue
                    current=_live_variant_data(vid)
                    if not eligible(current):
                        continue
                    fresh=recipe(current,catalog())
                    if not fresh or fresh[0].pk!=item['ps']:
                        continue
                    cells,snap=index(today,rates)
                    if not safe(snap,today) or reasons(fresh[1],cells,policy)!=item['colors']:
                        continue
                    record=dict(vid=vid,time=report['time'],status='در انتظار بررسی')
                    report['history'].insert(0,record)
                    save(GUARD,report)
                    deactivate_variant(vid)
                    if _live_variant_data(vid).get('active') is not False:
                        raise ValueError('post-check')
                    record['status']='غیرفعال شد'
                    item['done']=True
                    save(GUARD,report)
                    break
            except Exception as exc:
                report['error']=error_label(exc)
                report['blocked']=True
                self.stderr.write('DK variants: '+report['error'])
            save(GUARD,report)
            self.stdout.write('DK candidates=%s live=%s blocked=%s' % (len(report['items']),live,report['blocked']))
