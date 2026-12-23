import io, os, sys, time, collections
sys.path.insert(0,'scripts'); import naip
import numpy as np
from PIL import Image
from shapely.geometry import box
os.makedirs('out',exist_ok=True); log=open('out/log.txt','w')
def p(*a): s=' '.join(map(str,a)); print(s,flush=True); log.write(s+'\n'); log.flush()
import math
for s,bb in {'nh':(-71.7,43.7,-71.6,43.8),'nh-north':(-71.3,44.9,-71.2,45.0),'nh-coast':(-70.95,42.95,-70.85,43.05),'ri':(-71.5,41.7,-71.4,41.8),'ma':(-72.3,42.3,-72.2,42.4),'ny-adk':(-74.1,44.2,-74.0,44.3),'ny-west':(-78.8,42.8,-78.7,42.9),'ny-nyc':(-74.0,40.7,-73.9,40.8),'me-n':(-69.2,46.9,-69.1,47.0),'me-s':(-70.3,43.6,-70.2,43.7),'me-e':(-67.5,45.0,-67.4,45.1)}.items():
    i=naip.items(bb); p(s,dict(collections.Counter((q[0][:4],q[3]) for q in i)))
P={'plymouth-nh':(43.7589,-71.6888),'whitemtns-nh':(44.27,-71.30),'providence-ri':(41.824,-71.4128),'lakeplacid-ny':(44.2795,-73.9799),'allagash-me':(46.9,-69.2)}
for n,(la,lo) in P.items():
    N=2**17/32; bx=int((lo+180)/360*N); by=int((1-math.asinh(math.tan(math.radians(la)))/math.pi)/2*N)
    a=time.time(); img,got=naip.read_block(bx,by,box(-80,40,-66,48)); t=time.time()-a
    fx=int(((lo+180)/360*N-bx)*8192); fy=int(((1-math.asinh(math.tan(math.radians(la)))/math.pi)/2*N-by)*8192)
    x0=min(max(fx-384,0),8192-768); y0=min(max(fy-384,0),8192-768)
    Image.fromarray(img[y0:y0+768,x0:x0+768]).save(f'out/{n}.jpg',quality=92)
    Image.fromarray(img).resize((900,900),Image.BOX).save(f'out/{n}-block.jpg',quality=85)
    k={}
    for q in (40,50,60):
        w=0;m=0
        for i in range(0,8192,256*4):
            for j in range(0,8192,256*4):
                o=io.BytesIO(); Image.fromarray(img[i:i+256,j:j+256]).save(o,'WEBP',quality=q,method=4); w+=len(o.getvalue()); m+=1
        k[q]=round(w/m/1024,1)
    p(n,'block',round(t),'s covered',round(float(got.mean()),3),'KB/tile by quality',k)
log.close()
