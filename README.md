# Code of Survival map packs

Offline state maps downloaded by the Code of Survival app (Express Solutions LLC). Each state is cut to its real
outline (US Census cartographic boundaries) and comes as three files in the `maps-v1` release:

| File | What it is | Source and license |
|---|---|---|
| `<state>.pmtiles` | Roads, trails, water, places, street and trail level | © OpenStreetMap contributors, Open Database License; Protomaps basemap |
| `<state>-terrain.pmtiles` | Elevation for terrain shading | © Mapterhorn (see mapterhorn.com/attribution) |
| `<state>-contours.pmtiles` | 40 ft contour lines, 200 ft index lines | USGS 3DEP 1 arc-second elevation, public domain |
| `<state>-satellite*.pmtiles` | Aerial photos (Vermont 1.7 m, other states 7 m), split into parts under 2 GB | USDA NAIP via USGS The National Map, public domain |

Rebuilt by `.github/workflows/build.yml` on every push to main.
