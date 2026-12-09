"""
C3 cleaning step 5: UNOSAT flood extent FL20251128LKA (Cyclone Ditwah, satellite 26 Nov - 2 Dec 2025).

Input : UNOSAT_DIR/Multisensors_20251126_20251202_FloodExtent_SriLanka.shp   new water = flood
        UNOSAT_DIR/Multisensors_20251126_20251202_WaterExtent_SriLanka.shp   all water (flood + normal water)
        UNOSAT_DIR/S2_20251130_20251202_CloudObstruction.shp                 cloud (area not seen), optional
        UNOSAT_DIR/S2_20251130_20251202_AnalysisExtent.shp                   area analysed, optional
        PROCESSED/c3_gampaha_boundary.gpkg                 (step 1)
        PROCESSED/c3_flood_nov2025_irrigation.gpkg         (step 3, for comparison)
Output: PROCESSED/c3_flood_nov2025_unosat.gpkg   layers: flood, water_all, normal_water, cloud, analysis_extent
        PROCESSED/clean_05_report.txt

The national layers are single huge polygons, so they are split into parts and cut to a box
around Gampaha before any heavy work.

Usage (inside c3env):
    python clean_05_unosat.py UNOSAT_DIR PROCESSED_FOLDER
"""
import sys
import time
from pathlib import Path

import geopandas as gpd
from shapely.ops import unary_union
from shapely.validation import make_valid

CRS_OUT = "EPSG:5235"
SOURCE = "UNOSAT FL20251128LKA (CC BY-SA), satellite 26 Nov - 2 Dec 2025"
LAYERS = {
    "flood": "Multisensors_20251126_20251202_FloodExtent_SriLanka.shp",
    "water_all": "Multisensors_20251126_20251202_WaterExtent_SriLanka.shp",
    "cloud": "S2_20251130_20251202_CloudObstruction.shp",
    "analysis_extent": "S2_20251130_20251202_AnalysisExtent.shp",
}


def polygons_only(g):
    if g is None or g.is_empty:
        return None
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(parts) if parts else None


def load_clipped(path, outline_5235):
    """Read a (possibly national) layer and return one geometry inside Gampaha, in EPSG:5235."""
    gdf = gpd.read_file(path)
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    # keep 2D only (the .prj carries a vertical datum)
    gdf = gdf.set_crs(gdf.crs.to_2d() if hasattr(gdf.crs, "to_2d") else gdf.crs, allow_override=True)
    parts = gdf[["geometry"]].explode(index_parts=False)
    box = outline_5235.buffer(1000).to_crs(parts.crs).total_bounds  # 1 km margin
    parts = parts.cx[box[0]:box[2], box[1]:box[3]]
    if parts.empty:
        return None, 0
    bad = int((~parts.geometry.is_valid).sum())
    parts["geometry"] = parts.geometry.apply(lambda g: polygons_only(make_valid(g)))
    parts = parts[parts.geometry.notna()].to_crs(CRS_OUT)
    clipped = gpd.clip(parts, outline_5235)
    clipped["geometry"] = clipped.geometry.apply(polygons_only)
    clipped = clipped[clipped.geometry.notna() & ~clipped.geometry.is_empty]
    if clipped.empty:
        return None, bad
    return unary_union(list(clipped.geometry)), bad


def main(unosat_dir, proc):
    unosat_dir, proc = Path(unosat_dir), Path(proc)
    lines = []

    def say(s=""):
        print(s, flush=True)
        lines.append(s)

    outline = gpd.read_file(proc / "c3_gampaha_boundary.gpkg").to_crs(CRS_OUT)
    district_km2 = outline.area.sum() / 1e6

    geoms = {}
    for name, fname in LAYERS.items():
        p = unosat_dir / fname
        if not p.exists():
            say(f"{name:<16} file not found, skipped ({fname})")
            continue
        t0 = time.time()
        say(f"{name:<16} reading {fname} ...")
        g, bad = load_clipped(p, outline)
        geoms[name] = g
        km2 = g.area / 1e6 if g is not None else 0.0
        say(f"{'':<16} fixed {bad} shapes; {km2:.2f} km2 inside Gampaha "
            f"({100 * km2 / district_km2:.1f}% of district)  [{time.time() - t0:.0f} s]")

    # Normal (permanent) water = all water minus flood
    if geoms.get("water_all") is not None:
        flood = geoms.get("flood")
        normal = geoms["water_all"].difference(flood) if flood is not None else geoms["water_all"]
        geoms["normal_water"] = polygons_only(normal)
        say(f"{'normal_water':<16} {geoms['normal_water'].area / 1e6 if geoms['normal_water'] else 0:.2f} km2 "
            "(all water minus flood: lagoon, rivers, tanks)")

    say()
    cover = geoms.get("analysis_extent")
    if cover is not None:
        say(f"Later Sentinel-2 pass (30 Nov - 2 Dec) covers {100 * cover.area / 1e6 / district_km2:.1f}% of Gampaha; "
            "its cloud layer applies only there.")
    else:
        say("Later Sentinel-2 pass (30 Nov - 2 Dec) does not cover Gampaha; its cloud layer does not apply here.")

    # Compare with the Irrigation Dept Nov 2025 extent (step 3)
    irr_path = proc / "c3_flood_nov2025_irrigation.gpkg"
    if geoms.get("flood") is not None and irr_path.exists():
        irr = unary_union(list(gpd.read_file(irr_path, layer="extent").to_crs(CRS_OUT).geometry))
        u = geoms["flood"]
        inter = u.intersection(irr).area / 1e6
        union = u.union(irr).area / 1e6
        say()
        say("Comparison with Irrigation Dept Nov 2025 flood (step 3), inside Gampaha:")
        say(f"    UNOSAT flood:        {u.area / 1e6:8.2f} km2")
        say(f"    Irrigation flood:    {irr.area / 1e6:8.2f} km2")
        say(f"    Flooded in both:     {inter:8.2f} km2")
        say(f"    Agreement (overlap / union): {100 * inter / union:.1f}%")
        say(f"    Share of Irrigation flood also seen by UNOSAT: {100 * inter / (irr.area / 1e6):.1f}%")

    out = proc / "c3_flood_nov2025_unosat.gpkg"
    written = []
    for name, g in geoms.items():
        if g is None or g.is_empty:
            continue
        gpd.GeoDataFrame({"layer": [name], "area_km2": [round(g.area / 1e6, 3)], "source": [SOURCE]},
                         geometry=[g], crs=CRS_OUT).to_file(out, layer=name, driver="GPKG")
        written.append(name)
    say()
    say("Written:")
    say(f"    {out}  (layers: {', '.join(written)})")
    say(f"    {proc / 'clean_05_report.txt'}")
    (proc / "clean_05_report.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
