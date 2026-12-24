"""Builds a state's sharp satellite layer (zoom 17, about 0.85 m a pixel, like Vermont's), in several .pmtiles files.
Works in blocks (one zoom-12 tile = 32x32 zoom-17 tiles). Each block's zooms 12-17 are cut from one picture, so they always
match. Photo sources:
  naip   USDA NAIP originals (public domain) from Microsoft's Planetary Computer; YEARS sets which years come first
  ma     Massachusetts 2023 state photos (MassGIS, no restrictions)
  ct     Connecticut 2023 state photos (CT ECO, credit requested)
ma and ct have nothing past their state line; that part is filled from NAIP. Where nobody has a photo (Canada, open sea) the
picture is see-through, never white or black.
Usage: python3 scripts/sharp.py <state> <outdir>      SRC, YEARS, SLICE (0..SLICES-1, or "low" for zooms 8-11), SLICES, NAME, PROCS
       python3 scripts/sharp.py <state> <outdir> sample <lat> <lon>    one block, for checking"""
import io, json, math, os, sqlite3, subprocess, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
import cv2
import numpy as np
from PIL import Image
from shapely.geometry import box, shape
from shapely.prepared import prep
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import naip
ST, OUT = sys.argv[1], sys.argv[2]
SRC = os.environ.get('SRC', 'naip'); YEARS = [y for y in os.environ.get('YEARS', '').split(',') if y]
SLICE, SLICES = os.environ.get('SLICE', '0'), int(os.environ.get('SLICES', '1'))
NAME = os.environ.get('NAME', f'{ST}-sharp-{SLICE}'); PROCS = int(os.environ.get('PROCS', '3'))
poly = shape(json.load(open(f'outlines/{ST}.geojson'))['geometry']); P = prep(poly)
UA = {'User-Agent': naip.UA['User-Agent']}
CACHE = {'ma': 'https://tiles.arcgis.com/tiles/hGdibHYSPO59RG1h/arcgis/rest/services/orthos2023/MapServer/tile/{z}/{y}/{x}',
         'ct': 'https://cteco.uconn.edu/ctraster/rest/services/images/Ortho_2023_tiled/ImageServer/tile/{z}/{y}/{x}',
         'usgs': 'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}'}
CREDIT = {'naip': 'Aerial photos: USDA NAIP (public domain)', 'ma': 'Aerial photos: MassGIS 2023; USDA NAIP', 'ct': 'Aerial photos: CT ECO 2023 (UConn CLEAR, CT DEEP); USDA NAIP'}[SRC]
os.makedirs(OUT, exist_ok=True)

def tile(src, z, x, y):
    """RGBA 256x256, or None where the source has no tile."""
    for a in range(7):
        try:
            b = urllib.request.urlopen(urllib.request.Request(CACHE[src].format(z=z, x=x, y=y), headers=UA), timeout=60).read()
            im = np.array(Image.open(io.BytesIO(b)).convert('RGBA'))
            if im.shape[:2] != (256, 256): im = cv2.resize(im, (256, 256), interpolation=cv2.INTER_AREA)
            rgb = im[:, :, :3]
            if rgb.min() >= 250 or rgb.max() <= 4 or (src == 'usgs' and rgb.std() < 2): return None     # a plain square: no photo
            return im
        except Exception as e:
            if '404' in str(e): return None
            if a == 6: raise RuntimeError(f'{src} {z}/{x}/{y}: {e}')
            time.sleep(2 * (a + 1))

def block_rgba(bx, by):
    if SURE:
        img, got = usgs_fill(bx, by, *naip.read_block_sure(bx, by, YEARS))
    elif SRC == 'naip':
        img, got = naip.read_block(bx, by, box(-180, -80, 180, 80), YEARS)
    else:
        img = np.zeros((8192, 8192, 3), np.uint8); got = np.zeros((8192, 8192), bool)
        need = [(i, j) for i in range(32) for j in range(32) if P.intersects(box(*naip.ll(17, bx * 32 + i, by * 32 + j)))]
        with ThreadPoolExecutor(6) as ex:
            for (i, j), t in zip(need, ex.map(lambda q: tile(SRC, 17, bx * 32 + q[0], by * 32 + q[1]), need)):
                if t is None: continue
                s = np.s_[j * 256:j * 256 + 256, i * 256:i * 256 + 256]; img[s] = t[:, :, :3]; got[s] = t[:, :, 3] > 250
        # past the state line some tiles are plain white or black instead of see-through
        small = img[::8, ::8]
        for near in (np.all(small >= 250, axis=2), np.all(small <= 5, axis=2)):
            n, lab, st, _ = cv2.connectedComponentsWithStats((near & got[::8, ::8]).astype(np.uint8), connectivity=4)
            for k in range(1, n):
                if st[k, cv2.CC_STAT_AREA] > 6000:      # about 0.3 square km of nothing: not a roof
                    m = cv2.dilate((lab == k).astype(np.uint8), np.ones((5, 5), np.uint8)); got &= cv2.resize(m, (8192, 8192), interpolation=cv2.INTER_NEAREST) == 0
        want = np.zeros_like(got)
        for i, j in need: want[j * 256:j * 256 + 256, i * 256:i * 256 + 256] = True
        hole = want & ~got
        if hole.any():
            im2, g2 = naip.read_block(bx, by, box(-180, -80, 180, 80), YEARS)
            f = hole & g2
            if f.any() and got.any():       # soften the join a little
                k = cv2.GaussianBlur((~got).astype(np.float32), (0, 0), 3)[:, :, None]
                edge = got & g2 & (k[:, :, 0] > 0.02)
                img[edge] = (img[edge] * (1 - k[edge]) + im2[edge] * k[edge]).astype(np.uint8)
            img[f] = im2[f]; got |= f
    return np.dstack([img, got.astype(np.uint8) * 255])

def usgs_fill(bx, by, img, got):
    """Last resort for a gap no NAIP file covers: USGS's own mosaic (zoom 16)."""
    small = ~got[::32, ::32]
    if not small.any() and got.all(): return img, got
    for i in range(16):
        for j in range(16):
            s = np.s_[j * 512:j * 512 + 512, i * 512:i * 512 + 512]
            if got[s].all() or not P.intersects(box(*naip.ll(16, bx * 16 + i, by * 16 + j))): continue
            t = tile('usgs', 16, bx * 16 + i, by * 16 + j)
            if t is None: continue
            t = cv2.resize(t[:, :, :3], (512, 512), interpolation=cv2.INTER_CUBIC); ok = ~got[s]
            for near in (np.all(t >= 246, axis=2), np.all(t <= 6, axis=2)):       # its own no-photo area
                n, lab, st, _ = cv2.connectedComponentsWithStats(near.astype(np.uint8), connectivity=4)
                for k in range(1, n):
                    if st[k, cv2.CC_STAT_AREA] > 1500: ok &= cv2.dilate((lab == k).astype(np.uint8), np.ones((9, 9), np.uint8)) == 0
            img[s][ok] = t[ok]; got[s] |= ok
    return img, got

SURE = False        # repair pass: check real pixels, use every year
def enc(t, cap):
    """WebP near cap bytes: busy woods get squeezed more than towns, where the detail matters."""
    rgb, a = t[:, :, :3], t[:, :, 3]
    if a.max() == 0: return None
    clear = a.min() < 250
    im = lambda r: Image.fromarray(np.dstack([r, a]) if clear else r)
    out = None
    for q, soft in ((38, 0), (30, 0), (24, 0), (24, .5), (20, .6)):
        r = cv2.GaussianBlur(rgb, (0, 0), soft) if soft else rgb
        o = io.BytesIO(); im(r).save(o, 'WEBP', quality=q, method=4); out = o.getvalue()
        if len(out) <= cap: break
    return out

def do_block(b, sure=False):
    global SURE; SURE = sure
    bx, by = b; cv2.setNumThreads(1); a = time.time()
    big = block_rgba(bx, by); out = []; z = 17
    while True:
        k = 2 ** (z - 12)
        for i in range(k):
            for j in range(k):
                x, y = bx * k + i, by * k + j
                if not P.intersects(box(*naip.ll(z, x, y))): continue
                d = enc(big[j * 256:j * 256 + 256, i * 256:i * 256 + 256], 7200 if z == 17 else 9500)
                if d: out.append((z, x, y, d))
        if z == 12: break
        al = big[:, :, 3:].astype(np.float32) / 255        # shrink without mixing in the see-through part's color
        h = big.shape[0] // 2
        s = cv2.resize(big[:, :, :3].astype(np.float32) * al, (h, h), interpolation=cv2.INTER_AREA); w = cv2.resize(al, (h, h), interpolation=cv2.INTER_AREA)
        big = np.dstack([np.clip(s / np.maximum(w, 1e-3)[:, :, None], 0, 255).astype(np.uint8), (w * 255).astype(np.uint8)]); z -= 1
    return b, out, time.time() - a

class Out:
    def __init__(self, name):
        self.path = f'{OUT}/{name}.mbtiles'; self.name = name
        if os.path.exists(self.path): os.remove(self.path)
        self.db = sqlite3.connect(self.path); self.zs = set(); self.bb = None; self.n = 0; self.size = 0
        self.db.execute('CREATE TABLE metadata (name text, value text)'); self.db.execute('CREATE TABLE tiles (zoom_level integer, tile_column integer, tile_row integer, tile_data blob)')
    def add(self, rows):
        for z, x, y, d in rows:
            b = naip.ll(z, x, y); self.zs.add(z); self.n += 1; self.size += len(d)
            self.bb = b if self.bb is None else (min(self.bb[0], b[0]), min(self.bb[1], b[1]), max(self.bb[2], b[2]), max(self.bb[3], b[3]))
            self.db.execute('INSERT INTO tiles VALUES (?,?,?,?)', (z, x, 2 ** z - 1 - y, d))
        self.db.commit()
    def close(self):
        c = poly.representative_point()
        meta = {'name': f'{ST} satellite', 'format': 'webp', 'type': 'baselayer', 'minzoom': min(self.zs), 'maxzoom': max(self.zs), 'bounds': ','.join(str(round(v, 5)) for v in self.bb),
                'center': f'{c.x:.4f},{c.y:.4f},{min(self.zs)}', 'attribution': CREDIT}
        self.db.executemany('INSERT INTO metadata VALUES (?,?)', [(k, str(v)) for k, v in meta.items()])
        self.db.execute('CREATE UNIQUE INDEX t ON tiles (zoom_level, tile_column, tile_row)'); self.db.commit(); self.db.close()
        pm = f'{OUT}/{self.name}.pmtiles'; subprocess.run(['pmtiles', 'convert', self.path, pm], check=True); os.remove(self.path)
        print(f'DONE {self.name}.pmtiles: {os.path.getsize(pm)} bytes, {self.n} tiles, zoom {min(self.zs)}-{max(self.zs)}', flush=True)

def blocks():
    x0, y0, x1, y1 = poly.bounds; n = 4096
    ty = lambda la: int((1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * n)
    return [(x, y) for x in range(int((x0 + 180) / 360 * n), int((x1 + 180) / 360 * n) + 1) for y in range(ty(y1), ty(y0) + 1) if P.intersects(box(*naip.ll(12, x, y)))]

if __name__ == '__main__':
    if len(sys.argv) > 3 and sys.argv[3] == 'sample':
        la, lo = float(sys.argv[4]), float(sys.argv[5]); b = (int((lo + 180) / 360 * 4096), int((1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * 4096))
        _, rows, t = do_block(b); T = {(z, x, y): d for z, x, y, d in rows}
        def mos(z, k, x0, y0):
            im = Image.new('RGB', (256 * k, 256 * k), '#f0f')
            for i in range(k):
                for j in range(k):
                    d = T.get((z, x0 + i, y0 + j))
                    if d: t_ = Image.open(io.BytesIO(d)).convert('RGBA'); im.paste(t_, (i * 256, j * 256), t_)
            return im
        fx, fy = (lo + 180) / 360 * 2 ** 17, (1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * 2 ** 17
        x0 = min(max(int(fx) - 1, b[0] * 32), b[0] * 32 + 29); y0 = min(max(int(fy) - 1, b[1] * 32), b[1] * 32 + 29)
        W = Image.new('RGB', (1546, 768)); W.paste(mos(17, 3, x0, y0), (0, 0)); W.paste(mos(14, 4, b[0] * 4, b[1] * 4).resize((768, 768)), (778, 0)); W.save(f'{OUT}/{ST}-{la}-{lo}.jpg', quality=90)
        kb = lambda f: round(sum(len(r[3]) for r in rows if f(r[0])) / max(1, sum(1 for r in rows if f(r[0]))) / 1024, 2)
        print('SAMPLE', ST, SRC, la, lo, f'{t:.0f}s, {len(rows)} tiles, KB/tile z17 {kb(lambda z: z == 17)} lower {kb(lambda z: z < 17)}', flush=True); sys.exit()
    if SLICE == 'low':
        o = Out(NAME); src = SRC if SRC != 'naip' else 'usgs'
        for z in range(8, 12):
            x0, y0, x1, y1 = poly.bounds; n = 2 ** z; ty = lambda la: int((1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * n)
            for x in range(int((x0 + 180) / 360 * n), int((x1 + 180) / 360 * n) + 1):
                for y in range(ty(y1), ty(y0) + 1):
                    if not P.intersects(box(*naip.ll(z, x, y))): continue
                    t = tile(src, z, x, y); u = tile('usgs', z, x, y) if src != 'usgs' and (t is None or t[:, :, 3].min() < 250) else None
                    if t is None: t = u
                    elif u is not None: a = (t[:, :, 3:] > 250); t = np.where(a, t, u)
                    d = enc(t, 14000) if t is not None else None
                    if d: o.add([(z, x, y, d)])
        o.close(); sys.exit()
    if len(sys.argv) > 3 and sys.argv[3] == 'fix':
        # Finished part in, repaired part out: every block with a see-through spot is built again the careful way.
        from pmtiles.reader import Reader, MmapSource, all_tiles
        T = {}; src = open(sys.argv[4], 'rb'); get = MmapSource(src)
        for (z, x, y), d in all_tiles(get): T[(z, x, y)] = d
        bl = sorted({(x, y) for z, x, y in T if z == 12} | {(x >> 5, y >> 5) for z, x, y in T if z == 17})
        gap = lambda d: d is None or (lambda im: im.mode == 'RGBA' and np.array(im)[:, :, 3].min() < 250)(Image.open(io.BytesIO(d)))
        def holes(b, T_, z=14):
            k = 2 ** (z - 12); n = 0.0
            for i in range(k):
                for j in range(k):
                    q = (z, b[0] * k + i, b[1] * k + j)
                    if not P.intersects(box(*naip.ll(*q))): continue
                    d = T_.get(q)
                    if d is None: n += 1
                    else:
                        im = Image.open(io.BytesIO(d))
                        if im.mode == 'RGBA': n += float((np.array(im)[:, :, 3] < 128).mean())
            return n
        todo = [(b, h) for b in bl for h in [holes(b, T)] if h > 0]
        # a gap too thin to show at zoom 14 still leaves see-through pixels at zoom 17
        seen = {b for b, _ in todo}
        thin = {(x >> 5, y >> 5) for (z, x, y), d in T.items() if z == 17 and (x >> 5, y >> 5) not in seen and gap(d)}
        todo += [(b, 0.001) for b in sorted(thin)]
        print(f'{NAME}: {len(bl)} blocks, {len(todo)} with see-through spots ({len(thin)} thin)', flush=True)
        a = time.time(); before = after = 0
        with ProcessPoolExecutor(PROCS) as ex:
            f = {ex.submit(do_block, b, True): (b, h) for b, h in todo}
            for i, r in enumerate(as_completed(f), 1):
                b, h = f[r]; _, rows, _ = r.result(); new = {(z, x, y): d for z, x, y, d in rows}; h2 = holes(b, new); before += h; after += h2
                if h2 <= h:
                    for q in [q for q in T if q[1] >> (q[0] - 12) == b[0] and q[2] >> (q[0] - 12) == b[1]]: del T[q]
                    T.update(new)
                lo0, la0, lo1, la1 = naip.ll(12, *b)
                if h2 > 0: print(f'  still open {(la0 + la1) / 2:.3f},{(lo0 + lo1) / 2:.3f}: {h:.2f} -> {h2:.2f} of 16', flush=True)
        o = Out(NAME); o.add([(z, x, y, d) for (z, x, y), d in sorted(T.items())]); o.close()
        print(f'FIXED {NAME}: see-through area {before:.2f} -> {after:.2f}, {(time.time() - a) / 60:.0f} min', flush=True); sys.exit()
    B = blocks(); w = [poly.intersection(box(*naip.ll(12, *b))).area + 1e-5 for b in B]; c = np.cumsum(w) / sum(w); S = int(SLICE)
    todo = [b for b, k in zip(B, c) if (S / SLICES < k <= (S + 1) / SLICES + (1e-9 if S == SLICES - 1 else 0))]
    print(f'{ST} {SRC} part {S + 1} of {SLICES}: {len(todo)} of {len(B)} blocks', flush=True)
    o = Out(NAME); a = time.time(); bad = []
    with ProcessPoolExecutor(PROCS) as ex:
        f = {ex.submit(do_block, b): b for b in todo}
        for i, r in enumerate(as_completed(f), 1):
            try: b, rows, t = r.result(); o.add(rows)
            except Exception as e: bad.append(f[r]); print('block failed', f[r], str(e)[:200], flush=True)
            if i % 5 == 0: print(f'  {i}/{len(todo)} blocks, {o.size / 1e6:.0f} MB, {(time.time() - a) / 60:.0f} min', flush=True)
    for b in bad:                      # one more try; a hole in the map is not acceptable
        _, rows, _ = do_block(b); o.add(rows)
    o.close()
