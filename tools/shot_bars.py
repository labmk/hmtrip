#!/usr/bin/env python3
"""The controls around every page, in a browser: the same place in Timeline, Map and Documents at four
widths, nothing scrolling sideways, and the everyday ways through the app walked with invented trips.

Runs the app itself, in this process, on a scratch database; needs the test dependencies, playwright and
its Chromium. HMTRIP_CHROMIUM names another browser binary.

  python3 tools/shot_bars.py [OUT_DIR]
"""
# ruff: noqa: E501, E702, E731
import hashlib, os, sys, tempfile, threading, time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
O = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
D = tempfile.mkdtemp()
os.makedirs(O, exist_ok=True)
sys.path.insert(0, str(ROOT))
os.environ.update(HMTRIP_DB=D+'/t.sqlite', HMTRIP_STORAGE=D+'/store', HMTRIP_SECRET='test-secret', HMTRIP_LLM='',
                  HMTRIP_TILES='0', HMTRIP_WEATHER='0', HMTRIP_DEALS='0', HMTRIP_TILE_CACHE=D+'/a',
                  HMTRIP_PHOTO_CACHE=D+'/b', HMTRIP_WEATHER_CACHE=D+'/c', HMTRIP_INSECURE_COOKIE='1')
from tests import hmc; hmc.install_env()
from app import settings_store; settings_store.use({})
from app import web, db, records, notes
import uvicorn, httpx

P = 8398; U = f'http://127.0.0.1:{P}'
threading.Thread(target=lambda: uvicorn.run(web.app, host='127.0.0.1', port=P, log_level='warning'), daemon=True).start()
time.sleep(1.2)
ck={'hm_access':hmc.token('hmadmin','admin')}
c=httpx.Client(base_url=U,cookies=ck,headers={'origin':U})
for n in('Lisbon','Alps','Hamburg'): c.post('/trips/new',data={'name':n})
con=db.connect(D+'/t.sqlite'); ids={r['name']:r['id'] for r in con.execute('select id,name from trips')}
def mk(n,t):
    f=f'{D}/{t}-{n}'; c=f'{t}{n}'.encode(); open(f,'wb').write(c); return f,hashlib.sha256(c).hexdigest(),len(c)
def fill(t,d0,docs=True):
    day=lambda n,h:f'{d0+timedelta(days=n)}T{h}:00'
    def tr(mode,num,a,b,s,e,ac,bc,**k): return records.create(con,t,'transport',dict(mode=mode,number=num,from_name=a,to_name=b,start_local=s,end_local=e,from_lat=ac[0],from_lng=ac[1],to_lat=bc[0],to_lng=bc[1],**k))
    ham=(53.63,9.99);lis=(38.77,-9.13);hot=(38.711,-9.139);por=(41.149,-8.585)
    f=tr('flight','XY 204','Hamburg','Lisbon',day(0,'09:40'),day(0,'12:35'),ham,lis,confirmation='ABC123',provider='Example Air')
    tr('taxi','','Lisbon Airport','Hotel Example',day(0,'13:10'),day(0,'13:40'),lis,hot)
    records.create(con,t,'lodging',dict(place_name='Hotel Example',address='Example St 1, Lisbon',start_local=day(0,'15:00'),end_local=day(3,'11:00'),lat=hot[0],lng=hot[1],confirmation='H-77',wifi='yes'))
    records.create(con,t,'activity',dict(place_name='Tile museum',address='Example Sq 4, Lisbon',start_local=day(1,'10:00'),end_local=day(1,'12:00'),lat=38.725,lng=-9.114))
    x=tr('train','IC 523','Lisbon Oriente','Porto Campanha',day(3,'12:39'),day(3,'15:28'),(38.768,-9.099),por,confirmation='R5T6',coach='3')
    records.create(con,t,'activity',dict(place_name='Cellar tour',address='Quay 9, Porto',start_local=day(4,'16:00'),end_local=day(4,'17:30'),lat=41.137,lng=-8.613))
    tr('flight','XY 871','Porto','Hamburg',day(6,'18:20'),day(6,'22:10'),(41.248,-8.681),ham,confirmation='ABC123',provider='Example Air')
    records.create(con,t,'wish',dict(place_name='Tram up the hill',address='Lisbon'))
    notes.add(con,t,'Museum is closed on Mondays'); con.commit()
    for i,ref in((f,'boarding-pass-1.pkpass'),(x,'ticket.pdf')):
        cur=con.execute("insert into documents(trip_id,filename,stored_path,sha256,byte_size) values(?,?,?,?,?)",(t,ref,*mk(ref,t)))
        con.execute('insert into item_documents(item_id,document_id) values(?,?)',(i if isinstance(i,int) else i[0] if isinstance(i,tuple) else i['id'],cur.lastrowid))
    con.execute("insert into documents(trip_id,filename,stored_path,sha256,byte_size) values(?,?,?,?,?)",(t,'scan-0412.jpg',*mk('scan-0412.jpg',t))); con.commit()
T=date.today()
fill(ids['Lisbon'],T-timedelta(days=2)); fill(ids['Hamburg'],T+timedelta(days=60))
L,A,H=ids['Lisbon'],ids['Alps'],ids['Hamburg']
from playwright.sync_api import sync_playwright
failed = []


def ok(name, good, detail=''):
    print('ok  ' if good else 'FAIL', name, '' if good else detail)
    if not good:
        failed.append(name)


errs=[]
def ctx(b,w,h,**k):
    x=b.new_context(viewport=dict(width=w,height=h),service_workers='block',**k); x.add_cookies([dict(name='hm_access',value=ck['hm_access'],url=U)]); g=x.new_page(); g.on('pageerror',lambda e:errs.append(str(e))); return g
if __name__ == '__main__':
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get('HMTRIP_CHROMIUM') or None)

        JS="""()=>{const r=s=>{const e=[...document.querySelectorAll(s)].find(e=>e.offsetWidth);if(!e)return null;const b=e.getBoundingClientRect();return [b.left,b.top,b.width,b.height].map(Math.round)};
        return {p1:r('.top .lead,.top .back'),p2:r('.top .name h1'),p3:r('.opts>summary'),p5:r('.acct>summary'),p6:r('.pill'),p7:r('.findbtn')||r('.find'),p8:r('.corner>summary,.b.corner'),p10:r('.tabs')}}"""
        for w,h,touch in((390,780,1),(320,600,1),(700,700,0),(1280,800,0)):
            g=ctx(b,w,h,has_touch=bool(touch)); seen=[]
            for v in('','&view=map','&view=docs'):
                g.goto(f'{U}/?trip={H}{v}'); g.wait_for_timeout(250); seen.append(g.evaluate(JS))
                ok(f'{w}{v} no overflow',g.evaluate('document.documentElement.scrollWidth<=innerWidth'),g.evaluate('document.documentElement.scrollWidth'))
            for k in seen[0]:
                x=[s[k] for s in seen]
                if k in('p6','p2') : x=[i and i[:2] for i in x]
                ok(f'{w} {k} same',x[0]==x[1]==x[2] and x[0] is not None,x)
        g=ctx(b,390,780,has_touch=True)
        # largest text
        g.goto(f'{U}/?trip={H}'); g.add_style_tag(content='html{font-size:200%!important}'); g.wait_for_timeout(200); g.screenshot(path=f'{O}/big.png')
        ok('large text no overflow',g.evaluate('document.documentElement.scrollWidth<=innerWidth'),g.evaluate('document.documentElement.scrollWidth'))
        # journey: today
        g.goto(f'{U}/?trip={L}'); g.wait_for_timeout(400)
        ok('opens at today',90<g.evaluate("document.querySelector('#today').getBoundingClientRect().top")<140)
        ok('today hidden in view',not g.is_visible('.act')); g.evaluate('scrollTo(0,0)'); g.wait_for_timeout(300); 
        g.mouse.move(200,400); [ (g.mouse.wheel(0,200),g.wait_for_timeout(60)) for _ in range(5)]; g.wait_for_timeout(300); ok('today shown away',g.is_visible('.act')); ok('tucked',g.evaluate("document.body.classList.contains('tuck')"))
        g.screenshot(path=f'{O}/act.png'); g.evaluate("document.querySelector('.act').click()"); g.wait_for_timeout(900); ok('today back',80<g.evaluate("document.querySelector('#today').getBoundingClientRect().top")<150,g.evaluate("document.querySelector('#today').getBoundingClientRect().top"))
        # sections keep place
        g.goto(f'{U}/?trip={H}'); g.wait_for_timeout(200); g.evaluate('scrollTo(0,500)'); g.wait_for_timeout(250); g.evaluate("document.querySelector('.pill a:nth-child(3)').click()"); g.wait_for_timeout(500)
        g.evaluate("document.querySelector('.pill a:nth-child(1)').click()"); g.wait_for_timeout(500); ok('place kept',abs(g.evaluate('scrollY')-500)<3,g.evaluate('scrollY'))
        # check line -> gap -> connect
        g.goto(f'{U}/?trip={H}'); g.wait_for_timeout(200); g.click('#to-check'); g.wait_for_timeout(300); ok('gap in view',g.evaluate("(()=>{const r=document.querySelector('#g1').getBoundingClientRect();return r.top>90&&r.bottom<innerHeight})()"))
        g.click('#g1 summary'); g.wait_for_timeout(150); g.screenshot(path=f'{O}/ans.png'); g.fill('#g1 .ans input[type=text]','taxi'); g.click('#g1 .ans button'); g.wait_for_timeout(500)
        ok('connected','1 to check' in g.inner_text('body'),g.inner_text('body')[:300])
        g.click('.gap-ignore button'); g.wait_for_timeout(500); ok('ignored',g.locator('#to-check').count()==0); g.click('.opts>summary'); g.click('text=Ignored, 1'); g.wait_for_timeout(300); g.screenshot(path=f'{O}/ign.png'); ok('ignored page',g.locator('.gap').count()==1)
        # search in place and back
        g.goto(f'{U}/?trip={H}'); g.evaluate('scrollTo(0,300)'); g.wait_for_timeout(150); g.click('.findbtn'); g.keyboard.type('ticket'); g.wait_for_timeout(600); ok('search',g.locator('.frow').count()>=1); g.click('.findx'); g.wait_for_timeout(200); ok('search closes to place',abs(g.evaluate('scrollY')-300)<3,g.evaluate('scrollY')); 
        g.click('.findbtn'); g.keyboard.type('Cellar'); g.wait_for_timeout(600); g.click('.frow'); g.wait_for_timeout(600); ok('hit opens card',g.evaluate("location.hash&&document.querySelector(location.hash+' .more').checked"),g.url)
        # tools
        g.goto(f'{U}/?trip={H}'); g.click('.tools>summary'); g.click('text=Add by hand'); g.wait_for_timeout(150); ok('by hand',g.is_visible('#byhand')); g.screenshot(path=f'{O}/byhand.png'); g.fill('#byhand [name=title_field]','Late lunch'); g.click('#byhand .bar button:first-child'); g.wait_for_timeout(500); ok('added','Late lunch' in g.inner_text('body'))
        g.click('.tools>summary'); g.click('text=Rename, archive'); g.wait_for_timeout(150); g.screenshot(path=f'{O}/this.png'); g.keyboard.press('Escape'); ok('dialog closes',not g.is_visible('#thistrip'))
        # offline mode
        g.click('.acct>summary'); vis=g.is_visible('text=Offline mode'); ok('offline entry',vis)
        if vis: g.click('text=Offline mode'); g.wait_for_timeout(150); g.screenshot(path=f'{O}/off.png'); g.click('#carry-keep'); g.wait_for_timeout(1500); ok('kept',g.evaluate("Object.keys(localStorage).some(k=>/consent/.test(k)&&localStorage[k]=='yes')")); g.screenshot(path=f'{O}/off2.png')
        g.goto(f'{U}/offline'); g.wait_for_timeout(500); g.screenshot(path=f'{O}/offl.png')
        # map
        g.goto(f'{U}/?trip={H}&view=map'); g.wait_for_timeout(500); ok('map box',g.evaluate("document.querySelector('.mapbox>svg').getAttribute('viewBox')").startswith('0 0 390'),g.evaluate("document.querySelector('.mapbox>svg').getAttribute('viewBox')"))
        # no js
        n=b.new_context(viewport=dict(width=390,height=780),java_script_enabled=False); n.add_cookies([dict(name='hm_access',value=ck['hm_access'],url=U)]); q=n.new_page(); q.goto(f'{U}/?trip={H}'); ok('nojs add form',q.is_visible('#byhand')); q.click('.tools>summary'); q.screenshot(path=f'{O}/nojs.png')
        q.goto(f'{U}/?trip={H}&view=map'); q.wait_for_timeout(200); ok('nojs map',q.is_visible('.mapbox img'))
        ok('no script errors', not errs, errs)
    print(f'pictures in {O}')
    sys.exit(1 if failed else 0)
