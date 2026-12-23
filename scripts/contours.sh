#!/usr/bin/env bash
# Contour lines for one state from USGS 3DEP 1 arc-second elevation (about 30 m, public domain).
# Lines are cut down to zoom 13 and stay sharp when zoomed in further. 40 ft lines, every 200 ft is a darker "index" line with a label. Output: <out>/<state>-contours.pmtiles
# Usage: scripts/contours.sh vermont /tmp/out      (needs gdal-bin, tippecanoe, python3 + shapely)
set -euo pipefail
ST=$1; OUT=$2; WORK=/tmp/dem-$ST; mkdir -p "$WORK" "$OUT"
OUTLINE=${OUTLINES:-maps/outlines}/$ST.geojson
read MINX MINY MAXX MAXY < <(python3 -c "import json;from shapely.geometry import shape;b=shape(json.load(open('$OUTLINE'))['geometry']).bounds;print(*b)")
# USGS tiles are named by their north-west corner: n45w073 covers 44..45 N and 73..72 W.
TILES=$(python3 -c "
import math
for lat in range(math.floor($MINY)+1, math.ceil($MAXY)+1):
  for lon in range(math.ceil(-$MAXX), math.ceil(-$MINX)+1):
    print(f'n{lat:02d}w{lon:03d}')")
for t in $TILES; do
  f="$WORK/$t.tif"
  [ -s "$f" ] || curl -sfL --retry 3 -o "$f" "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1/TIFF/current/$t/USGS_1_$t.tif" || { echo "no USGS tile $t (ocean or Canada)"; rm -f "$f"; }
done
gdalbuildvrt -q "$WORK/all.vrt" "$WORK"/n*.tif
gdalwarp -q -overwrite -cutline "$OUTLINE" -crop_to_cutline -dstnodata -9999 "$WORK/all.vrt" "$WORK/clip.tif"
gdal_contour -q -a m -i 12.192 -snodata -9999 "$WORK/clip.tif" "$WORK/c.gpkg"          # 12.192 m = 40 ft
ogr2ogr -f GeoJSONSeq "$WORK/c.geojsonl" "$WORK/c.gpkg" -lco RS=NO
python3 - "$WORK/c.geojsonl" "$WORK/c2.geojsonl" <<'PY'
import json, sys
with open(sys.argv[1]) as fi, open(sys.argv[2], 'w') as fo:
    for line in fi:
        f = json.loads(line); ft = int(round(f['properties']['m'] * 3.28084 / 40.0) * 40)
        idx = 1 if ft % 200 == 0 else 0
        f['properties'] = {'ft': ft, 'idx': idx}
        f['tippecanoe'] = {'minzoom': 10 if idx else 12}
        fo.write(json.dumps(f, separators=(',', ':')) + '\n')
PY
tippecanoe -q -f -o "$OUT/$ST-contours.pmtiles" -l contours -Z10 -z13 --no-tile-size-limit --simplification=4 -P "$WORK/c2.geojsonl"
ls -la "$OUT/$ST-contours.pmtiles"
