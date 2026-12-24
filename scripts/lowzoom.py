"""Rebuilds a state's zoomed-out photos (zoom 8-11) from its own sharp ones, so zooming in never changes the picture.
Usage: python3 scripts/lowzoom.py <state> <parts> <outdir>      USGS only fills what the sharp photos don't cover."""
import io, os, subprocess, sys
import cv2, numpy as np
from PIL import Image
st, n, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
os.environ['NAME'] = f'{st}-sharp1-low'; sys.argv = ['sharp.py', st, out]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sharp, naip
from shapely.geometry import box
from pmtiles.reader import MmapSource, all_tiles
T = {}
for i in range(n):
    f = f'{out}/z12-{i}.pmtiles'
    subprocess.run(['pmtiles', 'extract', f'https://github.com/joeupal-ui/code-of-survival-maps/releases/download/maps-v1/{st}-sharp1-{i}.pmtiles', f, '--minzoom=12', '--maxzoom=12'], check=True, stdout=subprocess.DEVNULL)
    with open(f, 'rb') as h:
        for (z, x, y), d in all_tiles(MmapSource(h)):
            if z == 12: T[(x, y)] = np.array(Image.open(io.BytesIO(d)).convert('RGBA'))
    os.remove(f)
print(st, len(T), 'zoom 12 photos', flush=True)
rows = []; z = 12
while z > 8:
    z -= 1; up = {}
    for x, y in {(a >> 1, b >> 1) for a, b in T}:
        big = np.zeros((512, 512, 4), np.float32)
        for i in (0, 1):
            for j in (0, 1):
                t = T.get((x * 2 + i, y * 2 + j))
                if t is not None: big[j * 256:j * 256 + 256, i * 256:i * 256 + 256] = t
        a = big[:, :, 3:] / 255; rgb = cv2.resize(big[:, :, :3] * a, (256, 256), interpolation=cv2.INTER_AREA); w = cv2.resize(a, (256, 256), interpolation=cv2.INTER_AREA)
        up[(x, y)] = np.dstack([np.clip(rgb / np.maximum(w, 1e-3)[:, :, None], 0, 255), w * 255]).astype(np.uint8)
    T = up
    for (x, y), t in sorted(T.items()):
        if not sharp.P.intersects(box(*naip.ll(z, x, y))): continue
        a = t[:, :, 3:].astype(np.float32) / 255
        if a.min() < 0.98:                       # past the state's photos: USGS, so there is no blank edge
            u = sharp.tile('usgs', z, x, y)
            if u is not None: t = np.dstack([(t[:, :, :3] * a + u[:, :, :3] * (1 - a)).astype(np.uint8), np.maximum(t[:, :, 3], u[:, :, 3])])
        d = sharp.enc(t, 18000)
        if d: rows.append((z, x, y, d))
o = sharp.Out(os.environ['NAME']); o.add(sorted(rows)); o.close()
