"""Build the Rwanda geography + exposure layer from real public datasets.

Inputs (backend/data/raw/, see scripts/download_public_data.py):
  boundaries/rwa_ADM{1,2,3}.geojson   geoBoundaries gbOpen (CC BY 4.0)
  dem/Copernicus_DSM_COG_30_*.tif     Copernicus GLO-90 DEM
  population/rwa_ppp_2020_UNadj.tif   WorldPop 2020, UN-adjusted (CC BY 4.0)
  osm/{health,schools,roads}.json     OpenStreetMap via Overpass (ODbL), optional

Output:
  data/processed/areas.geojson        provinces, districts and sectors with exposure attributes

Run:  python scripts/prepare_geodata.py
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.merge import merge
from rasterio.warp import Resampling, calculate_default_transform, reproject
from rasterstats import zonal_stats
from shapely.geometry import LineString, MultiPolygon, Point, Polygon
from shapely.validation import make_valid

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed" / "areas.geojson"

EQUAL_AREA = "ESRI:102022"  # Africa Albers Equal Area Conic
UTM = "EPSG:32735"  # UTM 35S, metres; good for slope over Rwanda
STEEP_DEG = 15.0

PROVINCE_SHORT = {
    "City of Kigali": "kigali",
    "Southern Province": "south",
    "Northern Province": "north",
    "Eastern Province": "east",
    "Western Province": "west",
}


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def to_multipolygon(geom):
    geom = make_valid(geom)
    if isinstance(geom, Polygon):
        return MultiPolygon([geom])
    if isinstance(geom, MultiPolygon):
        return geom
    polys = [g for g in getattr(geom, "geoms", []) if isinstance(g, Polygon)]
    for g in getattr(geom, "geoms", []):
        if isinstance(g, MultiPolygon):
            polys.extend(g.geoms)
    return MultiPolygon(polys)


def load_level(name: str) -> gpd.GeoDataFrame:
    gdf = gpd.read_file(RAW / "boundaries" / f"rwa_{name}.geojson").to_crs(4326)
    gdf["geometry"] = gdf.geometry.apply(to_multipolygon)
    return gdf[["shapeName", "shapeID", "geometry"]].rename(columns={"shapeName": "name", "shapeID": "source_id"})


def assign_parent(children: gpd.GeoDataFrame, parents: gpd.GeoDataFrame) -> list[int]:
    """Index of the parent sharing the largest overlap with each child."""
    c = children.to_crs(EQUAL_AREA)
    p = parents.to_crs(EQUAL_AREA)
    out = []
    for geom in c.geometry:
        overlaps = p.geometry.intersection(geom).area
        out.append(int(overlaps.values.argmax()))
    return out


def dem_layers(bounds: tuple[float, float, float, float]):
    tiles = sorted((RAW / "dem").glob("Copernicus_DSM_COG_30_*.tif"))
    if not tiles:
        print("  ! no DEM tiles found, terrain attributes will be empty")
        return None
    srcs = [rasterio.open(t) for t in tiles]
    pad = 0.05
    mosaic, transform = merge(srcs, bounds=(bounds[0] - pad, bounds[1] - pad, bounds[2] + pad, bounds[3] + pad))
    src_crs = srcs[0].crs
    for s in srcs:
        s.close()
    mosaic = mosaic[0].astype("float32")
    h, w = mosaic.shape
    dst_transform, dst_w, dst_h = calculate_default_transform(
        src_crs, UTM, w, h, *rasterio.transform.array_bounds(h, w, transform), resolution=90
    )
    elev = np.full((dst_h, dst_w), np.nan, dtype="float32")
    reproject(mosaic, elev, src_transform=transform, src_crs=src_crs, dst_transform=dst_transform,
              dst_crs=UTM, resampling=Resampling.bilinear, dst_nodata=np.nan)
    dy, dx = np.gradient(elev, 90.0, 90.0)
    slope = np.degrees(np.arctan(np.hypot(dx, dy))).astype("float32")
    steep = np.where(np.isnan(slope), np.nan, (slope >= STEEP_DEG).astype("float32"))
    return elev, slope, steep, dst_transform


def osm_points(name: str) -> gpd.GeoDataFrame | None:
    path = RAW / "osm" / f"{name}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    pts = []
    for el in data.get("elements", []):
        if "lat" in el:
            pts.append(Point(el["lon"], el["lat"]))
        elif "center" in el:
            pts.append(Point(el["center"]["lon"], el["center"]["lat"]))
    return gpd.GeoDataFrame(geometry=pts, crs=4326)


def osm_roads() -> gpd.GeoDataFrame | None:
    path = RAW / "osm" / "roads.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    lines = []
    for el in data.get("elements", []):
        geom = el.get("geometry")
        if el.get("tags", {}).get("highway", "primary").startswith("tertiary"):
            continue  # "main roads" are secondary and above; tertiary roads are used by prepare_infrastructure.py
        if el.get("type") == "way" and geom and len(geom) >= 2:
            lines.append(LineString([(g["lon"], g["lat"]) for g in geom]))
    return gpd.GeoDataFrame(geometry=lines, crs=4326) if lines else None


def main() -> int:
    print("Loading boundaries ...")
    prov = load_level("ADM1")
    dist = load_level("ADM2")
    sect = load_level("ADM3")

    prov["code"] = ["RW-P-" + PROVINCE_SHORT.get(n, slug(n)) for n in prov.name]
    prov["level"] = "province"
    prov["parent_code"] = None

    dist["parent_code"] = [prov.code.iloc[i] for i in assign_parent(dist, prov)]
    dist["code"] = ["RW-D-" + slug(n) for n in dist.name]
    dist["level"] = "district"

    parent_idx = assign_parent(sect, dist)
    sect["parent_code"] = [dist.code.iloc[i] for i in parent_idx]
    codes, seen = [], set()
    for n, i in zip(sect.name, parent_idx):
        code = f"RW-S-{slug(dist.name.iloc[i])}-{slug(n)}"
        k = 2
        base = code
        while code in seen:
            code = f"{base}-{k}"
            k += 1
        seen.add(code)
        codes.append(code)
    sect["code"] = codes
    sect["level"] = "sector"
    print(f"  {len(prov)} provinces, {len(dist)} districts, {len(sect)} sectors")

    sect["area_km2"] = sect.to_crs(EQUAL_AREA).area / 1e6

    print("Terrain (Copernicus GLO-90 DEM) ...")
    layers = dem_layers(tuple(sect.total_bounds))
    if layers is not None:
        elev, slope, steep, tr = layers
        s_utm = sect.to_crs(UTM)
        ez = zonal_stats(s_utm, elev, affine=tr, stats=["mean", "min", "max"], nodata=np.nan, all_touched=True)
        sz = zonal_stats(s_utm, slope, affine=tr, stats=["mean"], nodata=np.nan, all_touched=True)
        stz = zonal_stats(s_utm, steep, affine=tr, stats=["mean"], nodata=np.nan, all_touched=True)
        sect["elevation"] = [z["mean"] for z in ez]
        sect["elevation_range"] = [(z["max"] - z["min"]) if z["max"] is not None else None for z in ez]
        sect["slope"] = [z["mean"] for z in sz]
        sect["steep_area_fraction"] = [z["mean"] for z in stz]
    else:
        for c in ["elevation", "elevation_range", "slope", "steep_area_fraction"]:
            sect[c] = None

    print("Population (WorldPop 2020 UN-adjusted) ...")
    pop_path = RAW / "population" / "rwa_ppp_2020_UNadj.tif"
    if pop_path.exists():
        with rasterio.open(pop_path) as src:
            arr = src.read(1).astype("float64")
            if src.nodata is not None:
                arr[arr == src.nodata] = np.nan
            pz = zonal_stats(sect, arr, affine=src.transform, stats=["sum"], nodata=np.nan)
        sect["population_estimate"] = [z["sum"] for z in pz]
        sect["population_density"] = sect.population_estimate / sect.area_km2
    else:
        sect["population_estimate"] = None
        sect["population_density"] = None

    print("Infrastructure (OpenStreetMap) ...")
    sources = {
        "boundaries": "geoBoundaries gbOpen RWA (CC BY 4.0)",
        "elevation": "Copernicus GLO-90 DEM (zonal mean)",
        "slope": "Derived from Copernicus GLO-90 DEM at 90 m",
        "population_estimate": "WorldPop 2020 UN-adjusted, 100 m (CC BY 4.0)",
    }
    for col, name in [("health_facilities", "health"), ("schools", "schools")]:
        pts = osm_points(name)
        if pts is None or pts.empty:
            sect[col] = None
            continue
        j = gpd.sjoin(pts, sect[["code", "geometry"]], predicate="within")
        sect[col] = sect.code.map(j.groupby("code").size()).fillna(0).astype(int)
        sources[col] = "OpenStreetMap contributors (ODbL), completeness varies"
    roads = osm_roads()
    if roads is not None:
        r = gpd.overlay(roads.to_crs(UTM), sect[["code", "geometry"]].to_crs(UTM), how="intersection", keep_geom_type=True)
        r["km"] = r.length / 1000
        sect["main_roads_km"] = sect.code.map(r.groupby("code").km.sum()).fillna(0.0)
        sources["main_roads_km"] = "OpenStreetMap motorway/trunk/primary/secondary (ODbL)"
    else:
        print("  ! roads.json missing, main_roads_km left empty")
        sect["main_roads_km"] = None

    # ---- aggregate sectors up to districts and provinces
    num_sum = ["area_km2", "population_estimate", "health_facilities", "schools", "main_roads_km"]
    num_wmean = ["elevation", "slope", "steep_area_fraction"]

    def aggregate(parent: gpd.GeoDataFrame, children: pd.DataFrame) -> gpd.GeoDataFrame:
        rows = []
        for code in parent.code:
            ch = children[children.parent_code == code]
            row = {}
            for c in num_sum:
                row[c] = None if ch[c].isna().all() else float(ch[c].sum())
            w = ch.area_km2
            for c in num_wmean:
                v = ch[c].astype(float)
                ok = v.notna()
                row[c] = float((v[ok] * w[ok]).sum() / w[ok].sum()) if ok.any() else None
            row["elevation_range"] = None
            rows.append(row)
        agg = pd.DataFrame(rows, index=parent.index)
        out = parent.copy()
        for c in agg.columns:
            out[c] = agg[c]
        out["population_density"] = out.population_estimate / out.area_km2
        return out

    dist = aggregate(dist, sect)
    prov = aggregate(prov, dist)

    cols = ["code", "name", "level", "parent_code", "source_id", "area_km2", "elevation", "elevation_range",
            "slope", "steep_area_fraction", "population_estimate", "population_density",
            "health_facilities", "schools", "main_roads_km", "geometry"]
    allg = pd.concat([prov[cols], dist[cols], sect[cols]], ignore_index=True)
    allg = gpd.GeoDataFrame(allg, geometry="geometry", crs=4326)
    for c in ["area_km2", "elevation", "elevation_range", "slope", "population_estimate", "population_density", "main_roads_km"]:
        allg[c] = allg[c].astype(float).round(2)
    allg["steep_area_fraction"] = allg.steep_area_fraction.astype(float).round(4)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    allg.to_file(OUT, driver="GeoJSON")
    (OUT.parent / "areas_sources.json").write_text(json.dumps(sources, indent=2))
    print(f"Wrote {OUT} ({len(allg)} areas)")
    s = allg[allg.level == "sector"]
    print(s[["elevation", "slope", "steep_area_fraction", "population_estimate", "health_facilities", "schools", "main_roads_km"]].describe().round(1).to_string())
    print("Total population:", round(s.population_estimate.sum()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
