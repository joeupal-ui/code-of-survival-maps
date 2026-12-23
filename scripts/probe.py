"""One-off check of photo sources: service details, speed, and side-by-side samples at zoom 17."""
import io, json, math, time, urllib.request, os
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw
UA={'User-Agent':'CodeOfSurvival/0.1 (offline survival app by Express Solutions LLC; expresssolutions802@gmail.com)'}
S={'usda':'https://gis.apfo.usda.gov/arcgis/rest/services/NAIP/USDA_CONUS_PRIME/ImageServer/tile/{z}/{y}/{x}?blankTile=false',
 'usgs':'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}',
 'ma':'https://tiles.arcgis.com/tiles/hGdibHYSPO59RG1h/arcgis/rest/services/orthos2023/MapServer/tile/{z}/{y}/{x}',
 'ct':'https://cteco.uconn.edu/ctraster/rest/services/images/Ortho_2023_tiled/ImageServer/tile/{z}/{y}/{x}'}
def get(u,t=60):
    a=time.time()
    try:
        r=urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=t); b=r.read(); return r.status,b,time.time()-a,r.headers.get('content-type')
    except Exception as e: return str(e)[:90],b'',time.time()-a,''
os.makedirs('out',exist_ok=True); log=open('out/log.txt','w')
def p(*a): s=' '.join(map(str,a)); print(s,flush=True); log.write(s+'\n')
for n,u in S.items():
    b=u.split('/tile/')[0]+'?f=json'; st,d,t,_=get(b)
    try:
        j=json.loads(d); ti=j.get('tileInfo') or {}; L=ti.get('lods',[]); p(n,'cached',j.get('singleFusedMapCache'),'lods',[(l['level'],round(l['resolution'],3)) for l in L[:1]+L[-1:]],'size',ti.get('rows'),'sr',(ti.get('spatialReference') or {}).get('latestWkid'),'fmt',ti.get('format'),'|',(j.get('copyrightText') or '')[:200],'|',(j.get('description') or j.get('serviceDescription') or '')[:300].replace('\n',' '))
    except Exception as e: p(n,'info failed',st,e,d[:100])
st,d,t,_=get('https://tiles.arcgis.com/tiles/hGdibHYSPO59RG1h/arcgis/rest/services?f=json')
try: p('MA list',[s['name'] for s in json.loads(d)['services'] if 'rtho' in s['name'] or 'erial' in s['name'] or '202' in s['name']])
except Exception as e: p('MA list',st,e)
P={'plymouth-nh':(43.7589,-71.6888),'whitemtns-nh':(44.27,-71.30),'springfield-ma':(42.1015,-72.5898),'hartford-ct':(41.7637,-72.6851),'providence-ri':(41.824,-71.4128),'albany-ny':(42.6526,-73.7562),'lakeplacid-ny':(44.2795,-73.9799),'bangor-me':(44.8012,-68.7778),'allagash-me':(46.9,-69.2)}
def xy(la,lo,z): n=2**z; return int((lo+180)/360*n),int((1-math.asinh(math.tan(math.radians(la)))/math.pi)/2*n)
def mosaic(src,la,lo,z,k=3):
    x,y=xy(la,lo,z); im=Image.new('RGB',(256*k,256*k),'#f0f'); info=[]
    for i in range(k):
        for j in range(k):
            st,b,t,c=get(S[src].format(z=z,x=x+i-1,y=y+j-1))
            info.append((st,len(b),round(t,2)))
            try: im.paste(Image.open(io.BytesIO(b)).convert('RGB'),(256*i,256*j))
            except Exception: pass
    return im,info
for n,(la,lo) in P.items():
    ss=['usda']+(['ma'] if n.endswith('ma') else ['ct'] if n.endswith('ct') else [])
    row=[]
    for s in ss:
        im,i=mosaic(s,la,lo,17); p(n,s,i[:3]); row.append((s+' z17',im))
    im,i=mosaic('usgs',la,lo,16); p(n,'usgs16',i[:2]); row.append(('usgs z16',im))
    W=Image.new('RGB',(780*len(row),800)); d=ImageDraw.Draw(W)
    for k,(t,im) in enumerate(row): W.paste(im,(780*k,30)); d.text((780*k+5,8),f'{n} {t}',fill='white')
    W.save(f'out/{n}.jpg',quality=88)
# speed with 6 at a time
for s,la,lo in (('usda',43.6,-71.6),('ma',42.3,-72.2),('ct',41.6,-72.7)):
    x,y=xy(la,lo,17); us=[S[s].format(z=17,x=x+i%20,y=y+i//20) for i in range(300)]; a=time.time()
    with ThreadPoolExecutor(6) as ex: r=list(ex.map(get,us))
    sz=[len(q[1]) for q in r if q[0]==200]; 
    w=0
    for q in r[:60]:
        try: o=io.BytesIO(); Image.open(io.BytesIO(q[1])).convert('RGB').save(o,'WEBP',quality=60,method=4); w+=len(o.getvalue())
        except Exception: pass
    p('speed',s,round(300/(time.time()-a),1),'tiles/s ok',len(sz),'webp60 KB/tile',round(w/60/1024,1),set(str(q[0]) for q in r))
log.close()
