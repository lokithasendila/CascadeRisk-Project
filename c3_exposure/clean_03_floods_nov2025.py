"""
C3 cleaning step 3: November 2025 flood extent, 7 basins (Irrigation Dept, Flood__Nov2025).

Input : RAW/floods_nov2025_7basins.geojson
        PROCESSED/c3_gampaha_boundary.gpkg       Gampaha outline from step 1
Output: PROCESSED/c3_flood_nov2025_irrigation.gpkg
            layer "by_basin": flood polygons inside Gampaha, one row per basin, with area
            layer "extent"  : all of them merged into one flood extent
        PROCESSED/clean_03_report.txt

Usage (inside c3env):
    python clean_03_floods_nov2025.py RAW_FOLDER PROCESSED_FOLDER
"""
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union
from shapely.validation import make_valid

CRS_OUT = "EPSG:5235"
SOURCE = "Irrigation Dept Sri Lanka, Flood__Nov2025 FeatureServer (Cyclone Ditwah, Nov 2025)"
EVENT_DATE = "2025-11"


def polygons_only(g):
    if g is None or g.is_empty:
        return None
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(parts) if parts else None


def name_column(df):
    """Find the column that names the basin."""
    cols = [c for c in df.columns if c != "geometry"]
    for key in ("basin", "riv", "wshed", "name"):
        for c in cols:
            if key in c.lower() and not pd.api.types.is_numeric_dtype(df[c]) and df[c].nunique() > 1:
                return c
    return None


def main(raw, proc):
    raw, proc = Path(raw), Path(proc)
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    gdf = gpd.read_file(raw / "floods_nov2025_7basins.geojson")
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    say(f"Read {len(gdf)} features, CRS {gdf.crs.to_string()}")
    say(f"Columns: {[c for c in gdf.columns if c != 'geometry']}")
    say("Attributes:")
    for _, r in gdf.drop(columns="geometry").iterrows():
        say(f"    {dict(r)}")

    ncol = name_column(gdf)
    say(f"Basin name column used: {ncol}")
    gdf["basin"] = gdf[ncol].astype(str).str.strip() if ncol else [f"basin_{i + 1}" for i in range(len(gdf))]

    # Fix geometry
    bad = ~gdf.geometry.is_valid
    say(f"Invalid geometries fixed: {int(bad.sum())}")
    gdf["geometry"] = gdf.geometry.apply(lambda g: polygons_only(make_valid(g)) if g is not None else None)
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]

    # Reproject and clip to Gampaha
    gdf = gdf.to_crs(CRS_OUT)
    gdf["area_total_km2"] = gdf.geometry.area / 1e6
    outline = gpd.read_file(proc / "c3_gampaha_boundary.gpkg").to_crs(CRS_OUT)
    district_km2 = outline.area.sum() / 1e6

    clipped = gpd.clip(gdf[["basin", "area_total_km2", "geometry"]], outline)
    clipped["geometry"] = clipped.geometry.apply(polygons_only)
    clipped = clipped[clipped.geometry.notna() & ~clipped.geometry.is_empty].copy()
    clipped["area_gampaha_km2"] = (clipped.geometry.area / 1e6).round(3)
    clipped["area_total_km2"] = clipped["area_total_km2"].round(3)
    clipped["source"] = SOURCE
    clipped["event_date"] = EVENT_DATE

    say()
    say("Flooded area per basin (whole basin / inside Gampaha):")
    for _, r in gdf.sort_values("area_total_km2", ascending=False).iterrows():
        inside = clipped.loc[clipped["basin"] == r["basin"], "area_gampaha_km2"].sum()
        say(f"    {r['basin']:<30} {r['area_total_km2']:>9.2f} km2   {inside:>8.2f} km2 in Gampaha")

    extent = unary_union(list(clipped.geometry))
    ext = gpd.GeoDataFrame({"source": [SOURCE], "event_date": [EVENT_DATE]}, geometry=[extent], crs=CRS_OUT)
    flood_km2 = ext.area.sum() / 1e6
    say()
    say(f"Basins reaching Gampaha: {clipped['basin'].nunique()} ({', '.join(sorted(clipped['basin'].unique()))})")
    say(f"Flooded area in Gampaha (overlaps counted once): {flood_km2:.2f} km2 = {100 * flood_km2 / district_km2:.1f}% of the district")

    out = proc / "c3_flood_nov2025_irrigation.gpkg"
    clipped.to_file(out, layer="by_basin", driver="GPKG")
    ext.to_file(out, layer="extent", driver="GPKG")
    say()
    say("Written:")
    say(f"    {out}  (layers: by_basin, extent)")
    say(f"    {proc / 'clean_03_report.txt'}")
    (proc / "clean_03_report.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
