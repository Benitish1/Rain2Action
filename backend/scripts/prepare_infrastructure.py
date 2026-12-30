"""Build the infrastructure, drainage and land-cover layer from real public datasets.

Inputs: data/processed/areas.geojson, data/raw/ (scripts/download_public_data.py) and ESA WorldCover 2021
(read online from AWS open data at about 80 m, nothing is downloaded).

Outputs (committed, so a normal installation needs no downloads):
  data/processed/infrastructure.geojson.gz  roads split by sector, health facilities, schools
  data/processed/sector_exposure.json       per-sector road, river, land-cover and at-risk-asset figures

Run:  python scripts/prepare_infrastructure.py      (then scripts/load_infrastructure.py)
"""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import from_bounds
from rasterstats import zonal_stats
from shapely.geometry import LineString, Point, mapping
from shapely.ops import linemerge, unary_union

sys.path.insert(0, str(Path(__file__).resolve().parent))

from prepare_geodata import RAW, ROOT, STEEP_DEG, UTM, dem_layers  # noqa: E402

OUT = ROOT / "data" / "processed"
RIVER_BUFFER_M = 100.0  # screening distance for "close to a river or stream", not a flood-zone boundary
MAIN = {"motorway", "trunk", "primary", "secondary"}
WORLDCOVER = "/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif"
LAND = {"tree_cover": [10], "shrub_grass": [20, 30], "cropland": [40], "built_up": [50], "bare": [60], "water_wetland": [80, 90]}


def elements(name: str) -> list[dict]:
    return json.loads((RAW / "osm" / f"{name}.json").read_text(encoding="utf-8"))["elements"]


def lines(name: str, key: str) -> gpd.GeoDataFrame:
    rows = [{"cls": e["tags"][key].removesuffix("_link"), "name": e["tags"].get("name") or e["tags"].get("ref"),
             "geometry": LineString([(g["lon"], g["lat"]) for g in e["geometry"]])}
            for e in elements(name) if key in e.get("tags", {}) and len(e.get("geometry") or []) >= 2]
    return gpd.GeoDataFrame(rows, crs=4326)


def points(name: str, kind: str) -> gpd.GeoDataFrame:
    rows = []
    for e in elements(name):
        c = e if "lat" in e else e.get("center")
        if c:
            t = e.get("tags", {})
            rows.append({"kind": kind, "cls": t.get("amenity") or t.get("healthcare"), "name": t.get("name"),
                         "geometry": Point(c["lon"], c["lat"])})
    return gpd.GeoDataFrame(rows, crs=4326)


def slope_at(slope: np.ndarray, tr, xs, ys) -> np.ndarray:
    c = ((np.asarray(xs) - tr.c) / tr.a).astype(int)
    r = ((np.asarray(ys) - tr.f) / tr.e).astype(int)
    ok = (r >= 0) & (r < slope.shape[0]) & (c >= 0) & (c < slope.shape[1])
    out = np.full(len(c), np.nan)
    out[ok] = slope[r[ok], c[ok]]
    return out


def land_cover(sect: gpd.GeoDataFrame) -> pd.DataFrame:
    counts = pd.DataFrame(0.0, index=sect.code, columns=list(LAND))
    b = sect.total_bounds
    for tile, x0, x1 in (("S03E027", b[0], 30.0), ("S03E030", 30.0, b[2])):
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"), rasterio.open(WORLDCOVER.format(tile)) as src:
            w = from_bounds(x0, b[1], x1, b[3], src.transform).round_offsets().round_lengths()
            shape = (w.height // 8, w.width // 8)
            arr = src.read(1, window=w, out_shape=shape)
            tr = src.window_transform(w) * rasterio.Affine.scale(w.width / shape[1], w.height / shape[0])
        for code, z in zip(sect.code, zonal_stats(sect, arr, affine=tr, categorical=True, nodata=0)):
            for k, vals in LAND.items():
                counts.loc[code, k] += sum(z.get(v, 0) for v in vals)
    return counts.div(counts.sum(axis=1), axis=0)


def main() -> int:
    areas = gpd.read_file(OUT / "areas.geojson")
    sect = areas[areas.level == "sector"][["code", "area_km2", "geometry"]].reset_index(drop=True)
    s_utm = sect[["code", "geometry"]].to_crs(UTM)

    print("Terrain ...")
    _, slope, _, tr = dem_layers(tuple(sect.total_bounds))

    print("Roads ...")
    r = gpd.overlay(lines("roads", "highway").to_crs(UTM), s_utm, how="intersection", keep_geom_type=True).explode()
    r["geometry"] = r.geometry.segmentize(100)
    seg = []
    for i, g in enumerate(r.geometry):  # about 100 m pieces, each with the slope at its midpoint
        xy = np.asarray(g.coords)[:, :2]
        mid = (xy[1:] + xy[:-1]) / 2
        seg.append(pd.DataFrame({"i": i, "x": mid[:, 0], "y": mid[:, 1], "km": np.hypot(*np.diff(xy, axis=0).T) / 1000}))
    seg = pd.concat(seg, ignore_index=True)
    seg["slope"] = slope_at(slope, tr, seg.x, seg.y)
    r = r.reset_index(drop=True)
    seg = seg.join(r[["code", "cls"]], on="i")

    print("Waterways ...")
    ww = lines("waterways", "waterway")
    ww = ww[ww.cls.isin(["river", "stream", "canal"])].to_crs(UTM)
    w = gpd.overlay(ww[["cls", "geometry"]], s_utm, how="intersection", keep_geom_type=True)
    water_km = w.assign(km=w.length / 1000).groupby("code").km.sum()

    def river_distance(g: gpd.GeoDataFrame) -> np.ndarray:
        """Distance to the nearest mapped waterway, one value per input row."""
        j = gpd.sjoin_nearest(g[["geometry"]], ww[["geometry"]], distance_col="d")
        return j.groupby(level=0).d.min().reindex(g.index).to_numpy()

    seg["river_m"] = river_distance(gpd.GeoDataFrame(seg[["i"]], geometry=gpd.points_from_xy(seg.x, seg.y), crs=UTM))

    print("Facilities ...")
    f = pd.concat([points("health", "health"), points("schools", "school")], ignore_index=True).to_crs(UTM)
    f = gpd.sjoin(f, s_utm, predicate="within").drop(columns="index_right").reset_index(drop=True)
    f["slope_deg"] = slope_at(slope, tr, f.geometry.x, f.geometry.y)
    f["river_m"] = river_distance(f)

    print("Land cover (ESA WorldCover 2021) ...")
    lc = land_cover(sect)

    # ---- assets: one feature per sector, road class and road name
    r["km_slope"] = seg.assign(v=seg.km * seg.slope).groupby("i").v.sum()
    r["river_m"] = seg.groupby("i").river_m.min()
    r["km"] = r.length / 1000
    feats = []

    def feature(geom, **p):
        g = json.loads(json.dumps(mapping(geom)), parse_float=lambda x: round(float(x), 5))
        feats.append({"type": "Feature", "geometry": g, "properties": p})

    for (code, cls, name), g in r.assign(name=r.name.fillna("")).groupby(["code", "cls", "name"]):
        u = unary_union(list(g.geometry))
        u = linemerge(u) if u.geom_type == "MultiLineString" else u
        geom = gpd.GeoSeries([u.simplify(15)], crs=UTM).to_crs(4326).iloc[0]
        feature(geom, code=code, kind="road", asset_class=cls, name=name or None, length_km=round(g.km.sum(), 3),
                slope_deg=round(g.km_slope.sum() / g.km.sum(), 1), river_distance_m=round(g.river_m.min()))
    for x, g in zip(f.itertuples(), f.to_crs(4326).geometry):
        feature(g, code=x.code, kind=x.kind, asset_class=x.cls, name=x.name if isinstance(x.name, str) else None, length_km=None,
                slope_deg=None if np.isnan(x.slope_deg) else round(float(x.slope_deg), 1), river_distance_m=round(x.river_m))
    with gzip.GzipFile(OUT / "infrastructure.geojson.gz", "wb", mtime=0) as gz:
        gz.write(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")).encode())

    # ---- per-sector summary
    by_cls = seg.pivot_table(index="code", columns="cls", values="km", aggfunc="sum").reindex(sect.code).fillna(0)
    steep, near = seg.slope >= STEEP_DEG, seg.river_m <= RIVER_BUFFER_M
    steep_km = seg[steep].groupby("code").km.sum()
    risk_km = seg[steep | near].groupby("code").km.sum()
    fac_risk = f[(f.slope_deg >= STEEP_DEG) | (f.river_m <= RIVER_BUFFER_M)].groupby("code").size()
    out = {}
    for code, km2 in zip(sect.code, sect.area_km2):
        k = by_cls.loc[code]
        out[code] = {
            "main_roads_km": round(float(k[[c for c in k.index if c in MAIN]].sum()), 2),
            "road_km_by_class": {c: round(float(v), 2) for c, v in k.items() if v > 0},
            "road_km": round(float(k.sum()), 2), "steep_road_km": round(float(steep_km.get(code, 0)), 2),
            "at_risk_road_km": round(float(risk_km.get(code, 0)), 2),
            "waterway_km": round(float(water_km.get(code, 0)), 2),
            "drainage_density": round(float(water_km.get(code, 0)) / km2, 3),
            "at_risk_facilities": int(fac_risk.get(code, 0)),
            "land_cover": {c: round(float(v), 3) for c, v in lc.loc[code].items()},
        }
    (OUT / "sector_exposure.json").write_text(json.dumps(out, indent=0), encoding="utf-8")
    d = pd.DataFrame(out).T
    print(f"{len(feats)} assets; roads {d.road_km.sum():,.0f} km (main {d.main_roads_km.sum():,.0f}), "
          f"steep {d.steep_road_km.sum():,.0f} km, waterways {d.waterway_km.sum():,.0f} km, "
          f"facilities on steep land or near water {d.at_risk_facilities.sum()}")
    print("Sectors without mapped roads:", int((d.road_km == 0).sum()), "- without waterways:", int((d.waterway_km == 0).sum()))
    print("Mean land cover:", lc.mean().round(3).to_dict())
    return 0


if __name__ == "__main__":
    sys.exit(main())
