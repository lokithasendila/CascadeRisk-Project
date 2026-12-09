"""
C3 cleaning step 1: GN boundaries + Census 2024 (population, households).

Input : PROCESSED/gn_gampaha_census.geojson   (made by check_census_join.py)
Output: PROCESSED/c3_gn_gampaha_clean.gpkg     cleaned GN divisions, Sri Lanka Grid 1999 (EPSG:5235, metres)
        PROCESSED/c3_gn_gampaha_clean.csv      same table without geometry
        PROCESSED/c3_gampaha_boundary.gpkg     one outline of Gampaha district (EPSG:5235), used to clip steps 2-7
        PROCESSED/clean_01_report.txt

Usage (inside c3env):
    python clean_01_gn_census.py PROCESSED_FOLDER
"""
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union
from shapely.validation import make_valid

CRS_OUT = "EPSG:5235"  # SLD99 / Sri Lanka Grid 1999, metres
NUM_COLS = ["pop_total", "pop_male", "pop_female", "age_0_14", "age_15_59",
            "age_60_64", "age_65_plus", "households"]
KEEP = ["admin_code", "gnd_no", "gnd_name", "dsd_c", "dsd_name"] + NUM_COLS


def polygons_only(g):
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(parts) if parts else g


def main(proc):
    proc = Path(proc)
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    gdf = gpd.read_file(proc / "gn_gampaha_census.geojson")
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    say(f"Read {len(gdf)} GN polygons, CRS {gdf.crs.to_string()}")

    # 1. Keep only the useful columns
    gdf = gdf[[c for c in KEEP if c in gdf.columns] + ["geometry"]].copy()
    gdf["admin_code"] = pd.to_numeric(gdf["admin_code"], errors="coerce").astype("Int64")
    for c in ["gnd_name", "dsd_name", "gnd_no"]:
        if c in gdf.columns:
            gdf[c] = gdf[c].astype(str).str.strip()

    # 2. Water area (Negombo lagoon, admin_code 0): flag it, population 0
    gdf["is_water"] = gdf["admin_code"].fillna(0).eq(0)
    for c in NUM_COLS:
        gdf[c] = pd.to_numeric(gdf[c], errors="coerce")
        gdf.loc[gdf["is_water"], c] = 0
    say(f"Water areas flagged (population set to 0): {int(gdf['is_water'].sum())}")

    missing = gdf[~gdf["is_water"] & gdf["pop_total"].isna()]
    say(f"Land GN divisions with no population: {len(missing)}")
    for _, r in missing.iterrows():
        say(f"    {r['admin_code']}  {r['gnd_name']}")
    for c in NUM_COLS:
        gdf[c] = gdf[c].astype("Int64")

    # 3. Geometry checks
    empty = gdf.geometry.is_empty | gdf.geometry.isna()
    say(f"Empty geometries removed: {int(empty.sum())}")
    gdf = gdf[~empty].copy()
    bad = ~gdf.geometry.is_valid
    say(f"Invalid geometries fixed: {int(bad.sum())}")
    gdf.loc[bad, "geometry"] = gdf.loc[bad, "geometry"].apply(make_valid)
    # make_valid can return collections with lines/points; keep polygon parts only
    gdf["geometry"] = gdf.geometry.apply(polygons_only)
    still_bad = int((~gdf.geometry.is_valid).sum())
    say(f"Still invalid after fixing: {still_bad}")

    # 4. Reproject to metres and add area / density
    gdf = gdf.to_crs(CRS_OUT)
    gdf["area_km2"] = (gdf.geometry.area / 1e6).round(4)
    gdf["pop_density_km2"] = (gdf["pop_total"].astype("float") / gdf["area_km2"]).round(1)
    gdf.loc[gdf["is_water"], "pop_density_km2"] = 0

    # 5. Overlaps between GN polygons (should be tiny slivers at most)
    sample = gpd.overlay(gdf[["admin_code", "geometry"]], gdf[["admin_code", "geometry"]],
                         how="intersection", keep_geom_type=True)
    sample = sample[sample["admin_code_1"] < sample["admin_code_2"]]
    big = sample[sample.geometry.area > 100]  # > 100 m2
    say(f"Pairs of GN polygons overlapping by more than 100 m2: {len(big)}")

    # 6. Summary
    say()
    say(f"GN divisions:       {len(gdf)} ({int((~gdf['is_water']).sum())} land, {int(gdf['is_water'].sum())} water)")
    say(f"Total population:   {int(gdf['pop_total'].sum()):,}")
    say(f"Total households:   {int(gdf['households'].sum()):,}")
    say(f"Total area:         {gdf['area_km2'].sum():,.1f} km2")
    land = gdf[~gdf["is_water"]]
    say(f"GN area range:      {land['area_km2'].min():.3f} to {land['area_km2'].max():.2f} km2")
    say(f"Density range:      {land['pop_density_km2'].min():,.0f} to {land['pop_density_km2'].max():,.0f} people/km2")
    say(f"DS divisions:       {gdf['dsd_name'].nunique()}")

    # 7. Save
    gdf.to_file(proc / "c3_gn_gampaha_clean.gpkg", layer="gn", driver="GPKG")
    gdf.drop(columns="geometry").to_csv(proc / "c3_gn_gampaha_clean.csv", index=False)
    outline = gpd.GeoDataFrame({"name": ["Gampaha"]}, geometry=[gdf.union_all()], crs=CRS_OUT)
    outline.to_file(proc / "c3_gampaha_boundary.gpkg", layer="boundary", driver="GPKG")
    say()
    say("Written:")
    for f in ["c3_gn_gampaha_clean.gpkg", "c3_gn_gampaha_clean.csv", "c3_gampaha_boundary.gpkg", "clean_01_report.txt"]:
        say(f"    {proc / f}")
    (proc / "clean_01_report.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
