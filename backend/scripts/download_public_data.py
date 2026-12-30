"""Download the real public datasets that the geography and exposure layer is built from.

Writes to backend/data/raw/ (then run scripts/prepare_geodata.py and
scripts/prepare_infrastructure.py):

  boundaries/rwa_ADM{1,2,3}.geojson  geoBoundaries gbOpen, Rwanda (CC BY 4.0)
  dem/Copernicus_DSM_COG_30_*.tif    Copernicus GLO-90 DEM tiles covering Rwanda
                                     (free licence; "produced using Copernicus WorldDEM-90")
  population/rwa_ppp_2020_UNadj.tif  WorldPop 2020, 100 m, UN-adjusted (CC BY 4.0)
  osm/{health,schools,roads,waterways}.json  OpenStreetMap via Overpass API (ODbL). Optional: Overpass
                                     is often busy; missing files leave those exposure fields empty.

Usage:  python scripts/download_public_data.py [--skip-osm] [--force]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
UA = {"User-Agent": "rain2action-prototype/0.1 (public data download)"}

GEOBOUNDARIES_API = "https://www.geoboundaries.org/api/current/gbOpen/RWA/{level}/"
DEM_URL = ("https://copernicus-dem-90m.s3.amazonaws.com/Copernicus_DSM_COG_30_{lat}_00_{lon}_00_DEM/"
           "Copernicus_DSM_COG_30_{lat}_00_{lon}_00_DEM.tif")
DEM_TILES = [(lat, lon) for lat in ("S02", "S03") for lon in ("E028", "E029", "E030")]
WORLDPOP_URL = "https://data.worldpop.org/GIS/Population/Global_2000_2020/2020/RWA/rwa_ppp_2020_UNadj.tif"
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
            "https://overpass.private.coffee/api/interpreter"]
RW = 'area["ISO3166-1"="RW"][admin_level=2]->.rw;'
OSM_QUERIES = {
    "health": f'[out:json][timeout:240];{RW}(nwr["amenity"~"^(hospital|clinic|doctors|health_post)$"](area.rw);'
              f'nwr["healthcare"](area.rw););out center tags;',
    "schools": f'[out:json][timeout:240];{RW}(nwr["amenity"~"^(school|college|university)$"](area.rw););out center tags;',
    "roads": f'[out:json][timeout:280];{RW}way["highway"~"^(motorway|trunk|primary|secondary|tertiary)(_link)?$"](area.rw);'
             'out tags geom;',
    "waterways": f'[out:json][timeout:280];{RW}way["waterway"~"^(river|stream|canal)$"](area.rw);out tags geom;',
}


def fetch(url: str, dest: Path, force: bool, **kw) -> None:
    if dest.exists() and dest.stat().st_size > 0 and not force:
        print(f"  exists  {dest.relative_to(RAW)}")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, headers=UA, stream=True, timeout=300, **kw) as r:
        r.raise_for_status()
        tmp = dest.with_suffix(dest.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
        tmp.replace(dest)
    print(f"  saved   {dest.relative_to(RAW)} ({dest.stat().st_size / 1e6:.1f} MB)")


def boundaries(force: bool) -> None:
    print("geoBoundaries (ADM1 provinces, ADM2 districts, ADM3 sectors)")
    for level in ("ADM1", "ADM2", "ADM3"):
        meta = requests.get(GEOBOUNDARIES_API.format(level=level), headers=UA, timeout=60).json()
        url = meta.get("simplifiedGeometryGeoJSON") or meta["gjDownloadURL"]
        fetch(url, RAW / "boundaries" / f"rwa_{level}.geojson", force)


def dem(force: bool) -> None:
    print("Copernicus GLO-90 DEM")
    for lat, lon in DEM_TILES:
        fetch(DEM_URL.format(lat=lat, lon=lon), RAW / "dem" / f"Copernicus_DSM_COG_30_{lat}_00_{lon}_00_DEM.tif", force)


def population(force: bool) -> None:
    print("WorldPop 2020 (100 m, UN-adjusted)")
    fetch(WORLDPOP_URL, RAW / "population" / "rwa_ppp_2020_UNadj.tif", force)


def osm(force: bool) -> None:
    print("OpenStreetMap via Overpass (optional)")
    for name, query in OSM_QUERIES.items():
        dest = RAW / "osm" / f"{name}.json"
        if dest.exists() and dest.stat().st_size > 100 and not force:
            print(f"  exists  {dest.relative_to(RAW)}")
            continue
        for attempt, server in enumerate(OVERPASS * 2):
            try:
                fetch(server, dest, True, params={"data": query})
                # an overloaded Overpass server answers HTTP 200 with an HTML error page
                if not json.loads(dest.read_text(encoding="utf-8")).get("elements"):
                    raise ValueError("empty answer")
                break
            except (requests.RequestException, ValueError) as e:
                dest.unlink(missing_ok=True)
                print(f"  {name}: {server} failed ({e.__class__.__name__}); retrying")
                time.sleep(10 * (attempt + 1))
        else:
            print(f"  {name}: not downloaded. Exposure fields from it will be shown as 'not available'.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-osm", action="store_true", help="skip the OpenStreetMap downloads")
    ap.add_argument("--force", action="store_true", help="download again even if files exist")
    args = ap.parse_args()
    boundaries(args.force)
    dem(args.force)
    population(args.force)
    if not args.skip_osm:
        osm(args.force)
    print("Done. Next: python scripts/prepare_geodata.py, then python scripts/prepare_infrastructure.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
