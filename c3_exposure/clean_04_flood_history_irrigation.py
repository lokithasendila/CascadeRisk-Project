"""
C3 cleaning step 4: Irrigation Dept Flood_Map layers (historical flood events / scenarios).

These are NOT the Nov 2025 flood: each file names its own event in the column
"Flooding_area" (e.g. "Maha Oya (102) Flood 2016", "Kelani Ganga Flood 2012 Minor").

Input : FLOOD_DIR/<group>_Flood_Inundation_Area.geojson   flooded area polygons
        FLOOD_DIR/<group>_Flood_Inundation_GND.geojson    GN divisions marked as flooded
        FLOOD_DIR/<group>_Flood_Inundation_DSD.geojson    DS divisions marked as flooded (report only)
        PROCESSED/c3_gampaha_boundary.gpkg, PROCESSED/c3_gn_gampaha_clean.gpkg   (step 1)
Output: PROCESSED/c3_flood_history_irrigation.gpkg
            layer "extent"     : flooded area per event, clipped to Gampaha
            layer "gn_flooded" : Gampaha GN divisions marked as flooded, one row per GN per event
        PROCESSED/c3_gn_flood_history.csv   one row per Gampaha GN: in how many / which events it flooded
        PROCESSED/clean_04_report.txt

Usage (inside c3env):
    python clean_04_flood_history_irrigation.py FLOOD_DIR PROCESSED_FOLDER
"""
import re
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union
from shapely.validation import make_valid

CRS_OUT = "EPSG:5235"
SOURCE = "Irrigation Dept Sri Lanka, Flood_Map FeatureServer"
GAMPAHA_PREFIX = 12  # admin_code // 100000


def polygons_only(g):
    if g is None or g.is_empty:
        return None
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(parts) if parts else None


def read(path):
    gdf = gpd.read_file(path)
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    bad = int((~gdf.geometry.is_valid).sum())
    gdf["geometry"] = gdf.geometry.apply(lambda g: polygons_only(make_valid(g)) if g is not None else None)
    gdf = gdf[gdf.geometry.notna()].to_crs(CRS_OUT)
    return gdf, bad


def event_name(gdf):
    if "Flooding_area" not in gdf.columns:
        return "unknown"
    names = sorted(set(gdf["Flooding_area"].dropna().astype(str).str.strip()))
    name = " / ".join(names) if names else "unknown"
    return re.sub(r"Ganag\b", "Ganga", name)  # fix a typo in the source


def main(flood_dir, proc):
    flood_dir, proc = Path(flood_dir), Path(proc)
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    outline = gpd.read_file(proc / "c3_gampaha_boundary.gpkg").to_crs(CRS_OUT)
    district_km2 = outline.area.sum() / 1e6
    gn_clean = gpd.read_file(proc / "c3_gn_gampaha_clean.gpkg")
    gn_codes = set(gn_clean["admin_code"].dropna().astype(int))

    groups = sorted({p.name.split("_Flood_Inundation_")[0] for p in flood_dir.glob("*_Flood_Inundation_*.geojson")})
    say(f"Groups found: {groups}")

    extents, gn_rows = [], []
    for grp in groups:
        say()
        say(f"===== {grp} =====")

        # Flooded area
        p = flood_dir / f"{grp}_Flood_Inundation_Area.geojson"
        if p.exists():
            a, bad = read(p)
            ev = event_name(a)
            total = a.area.sum() / 1e6
            clipped = gpd.clip(a[["geometry"]], outline)
            clipped["geometry"] = clipped.geometry.apply(polygons_only)
            clipped = clipped[clipped.geometry.notna() & ~clipped.geometry.is_empty]
            geom = unary_union(list(clipped.geometry)) if len(clipped) else None
            inside = (geom.area / 1e6) if geom is not None else 0.0
            say(f"Area layer   event: {ev}")
            say(f"             fixed {bad} shapes; flooded {total:.2f} km2 in total, {inside:.2f} km2 in Gampaha "
                f"({100 * inside / district_km2:.1f}% of district)")
            if geom is not None and not geom.is_empty:
                extents.append({"group": grp, "event": ev, "area_gampaha_km2": round(inside, 3),
                                "area_total_km2": round(total, 3), "source": SOURCE, "geometry": geom})

        # Flooded GN divisions
        p = flood_dir / f"{grp}_Flood_Inundation_GND.geojson"
        if p.exists():
            g, bad = read(p)
            ev = event_name(g)
            g["admin_code"] = pd.to_numeric(g.get("admin_code"), errors="coerce").astype("Int64")
            in_gam = g[(g["admin_code"] // 100000) == GAMPAHA_PREFIX].copy()
            unmatched = sorted(set(in_gam["admin_code"].dropna().astype(int)) - gn_codes)
            say(f"GND layer    event: {ev}")
            say(f"             {len(g)} flooded GN divisions in total, {len(in_gam)} in Gampaha; "
                f"{len(in_gam) - len(unmatched)} match the cleaned GN list"
                + (f"; not in GN list: {unmatched}" if unmatched else ""))
            for _, r in in_gam.iterrows():
                gn_rows.append({"group": grp, "event": ev, "admin_code": int(r["admin_code"]),
                                "gnd_name": str(r.get("gnd_name", "")).strip(),
                                "dsd_name": str(r.get("dsd_name", "")).strip(),
                                "source": SOURCE, "geometry": r.geometry})

        # Flooded DS divisions (report only)
        p = flood_dir / f"{grp}_Flood_Inundation_DSD.geojson"
        if p.exists():
            d, _ = read(p)
            ev = event_name(d)
            gam = d[d.get("district_n", pd.Series(dtype=str)).astype(str).str.upper().eq("GAMPAHA")]
            say(f"DSD layer    event: {ev}")
            say(f"             Gampaha DS divisions: {sorted(gam['dsd_name'].astype(str)) if len(gam) else 'none'}")

    # Save layers
    out = proc / "c3_flood_history_irrigation.gpkg"
    def to_gdf(rows):
        if not rows:
            return gpd.GeoDataFrame({"group": [], "event": []}, geometry=[], crs=CRS_OUT)
        return gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_OUT)

    ext = to_gdf(extents)
    gnf = to_gdf(gn_rows)
    if len(ext):
        ext.to_file(out, layer="extent", driver="GPKG")
    if len(gnf):
        gnf.to_file(out, layer="gn_flooded", driver="GPKG")

    # One row per Gampaha GN: how many events flooded it
    tab = gn_clean[["admin_code", "gnd_name", "dsd_name"]].copy()
    tab["admin_code"] = tab["admin_code"].astype("Int64")
    if len(gnf):
        events = sorted(gnf["group"].unique())
        flags = (gnf.assign(v=1).pivot_table(index="admin_code", columns="group", values="v", aggfunc="max")
                 .reindex(columns=events).fillna(0).astype(int))
        flags.columns = [f"flooded_{c}" for c in flags.columns]
        tab = tab.merge(flags, left_on="admin_code", right_index=True, how="left")
        fcols = list(flags.columns)
        tab[fcols] = tab[fcols].fillna(0).astype(int)
        tab["n_events_flooded"] = tab[fcols].sum(axis=1)
    else:
        tab["n_events_flooded"] = 0
    tab.to_csv(proc / "c3_gn_flood_history.csv", index=False)

    say()
    say("=== Summary for Gampaha ===")
    say(f"GN divisions flooded in at least one event: {int((tab['n_events_flooded'] > 0).sum())} of {len(tab)}")
    for n, c in tab["n_events_flooded"].value_counts().sort_index().items():
        say(f"    flooded in {n} event(s): {c} GN divisions")
    if len(ext):
        allf = unary_union(list(ext.geometry))
        say(f"Area flooded in any event: {allf.area / 1e6:.2f} km2 ({100 * allf.area / 1e6 / district_km2:.1f}% of district)")
    say()
    say("Written:")
    for f in ["c3_flood_history_irrigation.gpkg (layers: extent, gn_flooded)", "c3_gn_flood_history.csv", "clean_04_report.txt"]:
        say(f"    {proc / f}")
    (proc / "clean_04_report.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
