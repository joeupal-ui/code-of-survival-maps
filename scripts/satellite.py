"""Builds the satellite (aerial photo) layer for one state from USGS The National Map imagery (USDA NAIP photos, public
domain). Downloads every map tile inside the state outline from zoom 8 up to MAXZOOM, re-saves them as WebP, and writes
one or more .pmtiles files under 1.8 GB each (GitHub release files must be under 2 GB).
Usage: python3 scripts/satellite.py <state> <maxzoom> <outdir> [outlines_dir]
Needs: shapely, pillow, and go-pmtiles on PATH (as 'pmtiles')."""
import io, json, math, os, sqlite3, subprocess, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from shapely.geometry import box, shape
from shapely.prepared import prep

ST, MAXZ, OUT = sys.argv[1], int(sys.argv[2]), sys.argv[3]
OUTLINES = sys.argv[4] if len(sys.argv) > 4 else 'maps/outlines'
poly = shape(json.load(open(f'{OUTLINES}/{ST}.geojson'))['geometry']); P = prep(poly)
URL = 'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}'
UA = {'User-Agent': 'CodeOfSurvival/0.1 (offline survival app by Express Solutions LLC; expresssolutions802@gmail.com)'}
LIMIT = 1.8e9
# Optional settings (environment):
#   SRC=vcgi   Vermont's own 2024 state photos (VCGI, free and unrestricted), USGS where a tile is missing
#   QUALITY    WebP quality (default 70)
#   SLICE/SLICES  build one strip of the state's top zoom (0..SLICES-1), or SLICE=SLICES for all lower zooms
#   NAME       file name start (default <state>-satellite)
SRC = os.environ.get('SRC', 'usgs'); QUALITY = int(os.environ.get('QUALITY', '70'))
SLICE, SLICES = int(os.environ.get('SLICE', '0')), int(os.environ.get('SLICES', '1'))
NAME = os.environ.get('NAME', f'{ST}-satellite'); THREADS = int(os.environ.get('THREADS', '8'))
VCGI = 'https://maps.vcgi.vermont.gov/arcgis/rest/services/EGC_services/IMG_VCGI_CLR_WM_CACHE/ImageServer/tile/{z}/{y}/{x}'
ATTR = ('Aerial photos: Vermont 2024 orthoimagery (VCGI, free public use); USDA NAIP via USGS' if SRC == 'vcgi'
        else 'Aerial photos: USDA NAIP via USGS The National Map (public domain)')
os.makedirs(OUT, exist_ok=True)

def bounds(z, x, y):
    n = 2 ** z; lat = lambda t: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * t / n))))
    return box(x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y))

def tiles(z):
    minx, miny, maxx, maxy = poly.bounds; n = 2 ** z
    ty = lambda la: int((1 - math.asinh(math.tan(math.radians(la))) / math.pi) / 2 * n)
    return [(z, x, y) for x in range(int((minx + 180) / 360 * n), int((maxx + 180) / 360 * n) + 1)
            for y in range(ty(maxy), ty(miny) + 1) if P.intersects(bounds(z, x, y))]

def blank(im):
    lo = [e[0] for e in im.getextrema()]; hi = [e[1] for e in im.getextrema()]
    return max(hi) <= 8 or min(lo) >= 247          # all black or all white (no photo there)

def fetch_from(url, t):
    z, x, y = t
    for a in range(6):
        try:
            b = urllib.request.urlopen(urllib.request.Request(url.format(z=z, x=x, y=y), headers=UA), timeout=60).read()
            im = Image.open(io.BytesIO(b)).convert('RGB')
            return None if blank(im) else im
        except Exception as e:
            if '404' in str(e) or '400' in str(e): return None
            time.sleep(2 * (a + 1))
    print('gave up on', t, url[:40], flush=True); return None

def fetch(t):
    im = fetch_from(VCGI, t) if SRC == 'vcgi' else None
    if im is None: im = fetch_from(URL, t)
    if im is None: return t, None
    o = io.BytesIO(); im.save(o, 'WEBP', quality=QUALITY, method=4); return t, o.getvalue()

class Part:
    def __init__(self, n):
        self.path = f'{OUT}/{NAME}-{n}.mbtiles'
        if os.path.exists(self.path): os.remove(self.path)
        self.db = sqlite3.connect(self.path); self.size = 0; self.zs = set(); self.box = None
        self.db.execute('CREATE TABLE metadata (name text, value text)')
        self.db.execute('CREATE TABLE tiles (zoom_level integer, tile_column integer, tile_row integer, tile_data blob)')
    def add(self, t, data):
        z, x, y = t; self.zs.add(z); self.size += len(data)
        b = bounds(z, x, y).bounds
        self.box = b if self.box is None else (min(self.box[0], b[0]), min(self.box[1], b[1]), max(self.box[2], b[2]), max(self.box[3], b[3]))
        self.db.execute('INSERT INTO tiles VALUES (?,?,?,?)', (z, x, (2 ** z - 1) - y, data))
    def close(self):
        b = self.box or poly.bounds        # the area this file really covers, so a map reading several files can skip the rest
        meta = {'name': f'{ST} satellite', 'format': 'webp', 'type': 'baselayer', 'minzoom': min(self.zs), 'maxzoom': max(self.zs),
                'bounds': ','.join(str(round(v, 5)) for v in b), 'center': f'{poly.centroid.x:.4f},{poly.centroid.y:.4f},{min(self.zs)}',
                'attribution': ATTR}
        self.db.executemany('INSERT INTO metadata VALUES (?,?)', [(k, str(v)) for k, v in meta.items()])
        self.db.execute('CREATE UNIQUE INDEX t ON tiles (zoom_level, tile_column, tile_row)'); self.db.commit(); self.db.close()
        pm = self.path.replace('.mbtiles', '.pmtiles')
        subprocess.run(['pmtiles', 'convert', self.path, pm], check=True); os.remove(self.path)
        print(f'{os.path.basename(pm)}: {os.path.getsize(pm) / 1e6:.0f} MB, zoom {min(self.zs)}-{max(self.zs)}', flush=True)

# Lower zooms first, then the top zoom in north-to-south rows, starting a new file before one passes 1.8 GB.
work = [t for z in range(8, MAXZ + 1) for t in sorted(tiles(z), key=lambda t: (t[0], t[2], t[1]))]
if SLICES > 1:
    top = sorted({t[1] for t in work if t[0] == MAXZ}); cut = [top[len(top) * i // SLICES] for i in range(SLICES)] + [top[-1] + 1]
    # SLICE = SLICES is the job for every zoom below the top one; 0..SLICES-1 are strips of the top zoom
    work = [t for t in work if t[0] < MAXZ] if SLICE == SLICES else [t for t in work if t[0] == MAXZ and cut[SLICE] <= t[1] < cut[SLICE + 1]]
print(f'{ST}: {len(work)} tiles to zoom {MAXZ}', flush=True)
parts, cur, done = [], None, 0
with ThreadPoolExecutor(THREADS) as ex:
    for t, data in ex.map(fetch, work, chunksize=16):
        done += 1
        if done % 5000 == 0: print(f'  {done}/{len(work)}', flush=True)
        if data is None: continue
        if cur is None or cur.size + len(data) > LIMIT:
            if cur: cur.close()
            cur = Part(len(parts) + 1); parts.append(cur)
        cur.add(t, data)
if cur: cur.close()
# A single part is named <state>-satellite.pmtiles
if len(parts) == 1:
    os.rename(f'{OUT}/{NAME}-1.pmtiles', f'{OUT}/{NAME}.pmtiles'); print('renamed to', f'{NAME}.pmtiles')
