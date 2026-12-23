"""Fill the blank edge of Vermont's state photos with USGS aerial photos.

Vermont's photo service (VCGI) has nothing past the state line: tiles along the border come back solid white (or black)
outside Vermont. Drawn on the map, that paints white blocks over New Hampshire, New York, Massachusetts and Quebec.
This rewrites a finished satellite .pmtiles file: every tile whose blank area touches its edge gets that area filled
from the same tile of USDA NAIP via USGS (public domain), blended over a few pixels. Other tiles are copied unchanged.

  python3 fix-border.py in.pmtiles out.pmtiles [--offline]

--offline makes the blank area transparent instead of fetching USGS (for testing without network).
"""
import json, mmap, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np
from pmtiles.reader import Reader, MmapSource, all_tiles
from pmtiles.tile import zxy_to_tileid
from pmtiles.writer import Writer

USGS = 'https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}'
UA = {'User-Agent': 'code-of-survival-maps (offline survival app; github.com/joeupal-ui)'}
QUALITY = 60

def blank_mask(img):
    """Pixels of the no-photo area: near-white or near-black, connected to the tile's edge. None if there is none."""
    hi = np.all(img >= 246, axis=2)
    lo = np.all(img <= 8, axis=2)
    out = None
    for near in (hi, lo):
        edge = np.concatenate([near[0], near[-1], near[:, 0], near[:, -1]])
        if edge.sum() < 4:
            continue
        n, lab = cv2.connectedComponents(near.astype(np.uint8), connectivity=4)
        touching = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
        m = np.isin(lab, list(touching))
        if m.sum() < 48:            # a few bright pixels at the edge (a roof, snow): leave alone
            continue
        out = m if out is None else (out | m)
    return out

USGS_MAX_Z = 16     # USGS serves these photos to zoom 16; deeper tiles are cut from their zoom-16 parent

def fetch(z, x, y):
    """The same spot from USGS, 256x256, or None if USGS has no photo there."""
    pz = min(z, USGS_MAX_Z); k = 2 ** (z - pz); px, py = x // k, y // k
    for a in range(5):
        try:
            b = urllib.request.urlopen(urllib.request.Request(USGS.format(z=pz, x=px, y=py), headers=UA), timeout=60).read()
            img = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                return None
            img = cv2.resize(img, (256, 256), interpolation=cv2.INTER_AREA) if img.shape[:2] != (256, 256) else img
            if k > 1:      # the part of the parent tile this tile covers, enlarged
                s = 256 // k; img = cv2.resize(img[(y % k) * s:(y % k + 1) * s, (x % k) * s:(x % k + 1) * s], (256, 256), interpolation=cv2.INTER_CUBIC)
            if img.std() < 4 or blank_mask(img) is not None and blank_mask(img).mean() > 0.5:
                return None   # USGS sends a plain square where it has no photo (Quebec, open water edges)
            return img
        except Exception as e:
            if '404' in str(e):
                return None
            time.sleep(2 * (a + 1))
    return None

def fill(item, offline):
    (z, x, y), img, m = item
    soft = cv2.GaussianBlur(cv2.dilate(m.astype(np.uint8) * 255, np.ones((5, 5), np.uint8)), (7, 7), 0).astype(np.float32) / 255
    other = None if offline else fetch(z, x, y)
    if other is not None:          # only fill where USGS has a photo; anything still blank becomes see-through
        hole = blank_mask(other)
        if hole is not None: other = None if hole.mean() > 0.5 else other
    if other is None:                 # nothing to fill with: make the blank area see-through instead
        rgba = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
        rgba[:, :, 3] = ((1 - soft) * 255).astype(np.uint8)
        ok, enc = cv2.imencode('.webp', rgba, [cv2.IMWRITE_WEBP_QUALITY, QUALITY])
        return (z, x, y), enc.tobytes(), 'clear'
    k = soft[:, :, None]
    out = (img.astype(np.float32) * (1 - k) + other.astype(np.float32) * k).astype(np.uint8)
    left = blank_mask(out)            # still blank where neither has a photo (Canada): see-through there
    if left is not None:
        cut = cv2.GaussianBlur(cv2.dilate(left.astype(np.uint8) * 255, np.ones((5, 5), np.uint8)), (7, 7), 0)
        rgba = cv2.cvtColor(out, cv2.COLOR_BGR2BGRA); rgba[:, :, 3] = 255 - cut
        ok, enc = cv2.imencode('.webp', rgba, [cv2.IMWRITE_WEBP_QUALITY, QUALITY])
        return (z, x, y), enc.tobytes(), 'filled+clear'
    ok, enc = cv2.imencode('.webp', out, [cv2.IMWRITE_WEBP_QUALITY, QUALITY])
    return (z, x, y), enc.tobytes(), 'filled'

def main():
    src, dst = sys.argv[1], sys.argv[2]
    offline = '--offline' in sys.argv
    f = open(src, 'rb')
    get = MmapSource(f)
    r = Reader(get)
    header, meta = r.header(), r.metadata()
    tiles, todo, n = {}, [], 0
    for (z, x, y), data in all_tiles(get):
        n += 1
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        m = blank_mask(img) if img is not None else None
        if m is None:
            tiles[zxy_to_tileid(z, x, y)] = bytes(data)
        else:
            todo.append(((z, x, y), img, m))
        if n % 20000 == 0:
            print(f'  read {n} tiles, {len(todo)} with a blank edge', flush=True)
    print(f'{src}: {n} tiles, {len(todo)} need filling', flush=True)
    counts = {'filled': 0, 'filled+clear': 0, 'clear': 0}
    with ThreadPoolExecutor(8) as ex:
        for (z, x, y), data, how in ex.map(lambda it: fill(it, offline), todo):
            tiles[zxy_to_tileid(z, x, y)] = data; counts[how] += 1
    print('done:', counts, flush=True)
    with open(dst, 'wb') as o:
        w = Writer(o)
        for tid in sorted(tiles):
            w.write_tile(tid, tiles[tid])
        w.finalize(dict(header), meta)
    f.close()
    print('wrote', dst, flush=True)

if __name__ == '__main__':
    main()
