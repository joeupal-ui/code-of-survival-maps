"""Builds the sharp top zoom (17, about 0.85 m a pixel) of a state's satellite layer from the original USDA NAIP photos
(public domain), read from Microsoft's Planetary Computer. Works one 32x32-tile block at a time: newest photos first, older
ones only where the newest have a gap.
Usage: python3 scripts/naip.py <state> <outdir> [outlines_dir]     Settings: SLICE/SLICES, NAME, QUALITY, YEARS=2023,2021"""
import io, json, math, os, sys, time, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image
from shapely.geometry import box, shape, mapping
from shapely.prepared import prep
os.environ.update(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_MAX_RETRY='6', GDAL_HTTP_RETRY_DELAY='2', VSI_CACHE='TRUE',
                  GDAL_HTTP_MULTIRANGE='YES', GDAL_HTTP_MERGE_CONSECUTIVE_RANGES='YES', CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tif', GDAL_CACHEMAX='512')
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.transform import from_bounds
API = 'https://planetarycomputer.microsoft.com/api/stac/v1/search'
SAS = 'https://planetarycomputer.microsoft.com/api/sas/v1/token/naip'
UA = {'User-Agent': 'CodeOfSurvival/0.1 (offline survival app by Express Solutions LLC; expresssolutions802@gmail.com)', 'Content-Type': 'application/json'}
Z, B = 17, 32
M = 20037508.342789244

def call(url, body=None):
    for a in range(7):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode() if body else None, headers=UA), timeout=60).read())
        except Exception as e:
            if a == 6: raise
            time.sleep(3 * (a + 1))
_tok = [None, 0]
def token():
    if time.time() - _tok[1] > 1500: _tok[0] = call(SAS)['token']; _tok[1] = time.time()
    return _tok[0]
def ll(z, x, y):
    n = 2 ** z; lat = lambda t: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * t / n))))
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)
def items(bb, years=None):
    r = call(API, {'collections': ['naip'], 'bbox': list(bb), 'limit': 200})['features']
    out = [(i['properties']['datetime'][:10], i['assets']['image']['href'], shape(i['geometry']), i['properties'].get('gsd')) for i in r]
    if years: out = [i for i in out if i[0][:4] in years]
    return sorted(out, key=lambda i: i[0][:4], reverse=True)
def opened(href, gsd):
    """0.3 m photos are read at their built-in half size (0.6 m): still finer than the 0.85 m map, and 4x less to download."""
    u = href + '?' + token()
    if (gsd or 0.6) < 0.5:
        try: return rasterio.open(u, overview_level=0)
        except Exception: pass
    return rasterio.open(u)
def read_block(bx, by, need, years=None):
    """RGB for block (bx, by), counted in blocks of B tiles at zoom Z, and which pixels have a photo."""
    n = 2 ** Z / B; size = B * 256; span = 2 * M / n
    l, t = -M + bx * span, M - by * span; tr = from_bounds(l, t - span, l + span, t, size, size)
    img = np.zeros((size, size, 3), np.uint8); got = np.zeros((size, size), bool)
    z0 = int(round(math.log2(n))); want = box(*ll(z0, bx, by)); left = want.intersection(need)
    for day, href, geom, gsd in items(want.bounds, years):
        if left.is_empty or not geom.intersects(left): continue
        for a in range(4):
            try:
                with opened(href, gsd) as src, WarpedVRT(src, crs='EPSG:3857', transform=tr, width=size, height=size, resampling=Resampling.cubic, add_alpha=True) as v:
                    g = geom.intersection(want).bounds            # only the part of the block this photo covers
                    X = lambda lo: (lo + 180) / 360 * 2 * M - M; Y = lambda la: math.asinh(math.tan(math.radians(la))) / math.pi * M
                    c0 = max(0, int((X(g[0]) - l) / span * size) - 40); c1 = min(size, int((X(g[2]) - l) / span * size) + 40)
                    r0 = max(0, int((t - Y(g[3])) / span * size) - 40); r1 = min(size, int((t - Y(g[1])) / span * size) + 40)
                    if c1 <= c0 or r1 <= r0: break
                    d = v.read(indexes=[1, 2, 3, v.count], window=((r0, r1), (c0, c1)))
                ok = (d[3] > 0) & (d[:3].max(axis=0) > 0) & ~got[r0:r1, c0:c1]
                img[r0:r1, c0:c1][ok] = np.moveaxis(d[:3], 0, -1)[ok]; got[r0:r1, c0:c1] |= ok
                left = left.difference(geom.buffer(-0.0003)); break
            except Exception as e:
                if a == 3: print('skipped', href.split('/')[-1], str(e)[:100], flush=True)
                else: time.sleep(4 * (a + 1))
    return img, got

def read_block_sure(bx, by, years=()):
    """Like read_block, but trusts pixels, not the outlines in the catalog (some are a little bigger than the photo, which
    left thin gaps). Uses every year if it has to, and trims each photo's rough edge where another one covers it."""
    import cv2
    n = 2 ** Z / B; size = B * 256; span = 2 * M / n
    l, t = -M + bx * span, M - by * span; tr = from_bounds(l, t - span, l + span, t, size, size)
    img = np.zeros((size, size, 3), np.uint8); got = np.zeros((size, size), bool); rim = np.zeros((size, size, 3), np.uint8); has = np.zeros((size, size), bool); dark = np.zeros((size, size), bool)
    want = box(*ll(int(round(math.log2(n))), bx, by))
    X = lambda lo: (lo + 180) / 360 * 2 * M - M; Y = lambda la: math.asinh(math.tan(math.radians(la))) / math.pi * M
    its = items(want.bounds); rank = lambda i: (years.index(i[0][:4]) if i[0][:4] in years else 50, -int(i[0][:4]))
    for day, href, geom, gsd in sorted(its, key=rank):
        g = geom.bounds; pad = 300
        c0 = max(0, int((X(g[0]) - l) / span * size) - pad); c1 = min(size, int((X(g[2]) - l) / span * size) + pad)
        r0 = max(0, int((t - Y(g[3])) / span * size) - pad); r1 = min(size, int((t - Y(g[1])) / span * size) + pad)
        if c1 <= c0 or r1 <= r0 or got[r0:r1, c0:c1].all(): continue
        for a in range(4):
            try:
                with opened(href, gsd) as src:
                    # some years label their infrared band as see-through: ignore that and go by the picture itself
                    own = any(c.name == 'alpha' for c in src.colorinterp)
                    with WarpedVRT(src, crs='EPSG:3857', transform=tr, width=size, height=size, resampling=Resampling.cubic, **({} if own else {'add_alpha': True})) as v:
                        w = ((r0, r1), (c0, c1))
                        if own: d = v.read(indexes=[1, 2, 3], window=w); d = np.concatenate([d, (d.max(axis=0, keepdims=True) > 0).astype(np.uint8) * 255])
                        else: d = v.read(indexes=[1, 2, 3, v.count], window=w)
                break
            except Exception as e:
                d = None
                if a == 3: print('skipped', href.split('/')[-1], str(e)[:120], flush=True)
                else: time.sleep(4 * (a + 1))
        if d is None: continue
        full = (d[3] > 250) & (d[:3].max(axis=0) > 0); dark[r0:r1, c0:c1] |= (d[3] > 250) & ~full; px = np.moveaxis(d[:3], 0, -1); s = np.s_[r0:r1, c0:c1]
        inner = cv2.erode(np.pad(full, 1, mode='edge').astype(np.uint8), np.ones((9, 9), np.uint8))[1:-1, 1:-1] > 0
        ok = inner & ~got[s]; img[s][ok] = px[ok]; got[s] |= ok
        ok = full & ~has[s]; rim[s][ok] = px[ok]; has[s] |= ok
    left = has & ~got; img[left] = rim[left]; got |= has
    # deep ponds can be pure black in a photo: small black spots are water, big ones are a photo's empty margin
    pond = dark & ~got
    if pond.any():
        k, lab, st, _ = cv2.connectedComponentsWithStats(pond.astype(np.uint8), connectivity=8)
        small = np.isin(lab, [i for i in range(1, k) if st[i, cv2.CC_STAT_AREA] < 300000]); img[small] = (12, 16, 20); got |= small
    return img, got
