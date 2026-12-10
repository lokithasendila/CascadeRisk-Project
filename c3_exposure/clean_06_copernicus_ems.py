"""
C3 cleaning step 6: Copernicus EMS EMSR851 (Cyclone Ditwah floods, Sri Lanka, Nov-Dec 2025).

Reads the vector zips directly (no unzipping needed).

Input : EMS_DIR/ems_EMSR851_02_kelani_delineation.zip         flood 30 Nov 2025 (PlanetScope) + modelled depth
        EMS_DIR/ems_EMSR851_02_kelani_delineation_monit1.zip  flood 3 Dec 2025 (Legion) + depth + maximum extent
        EMS_DIR/ems_EMSR851_07_malwana_grading.zip            flood + damaged buildings/roads 4 Dec 2025 (GeoEye-1)
        EMS_DIR/ems_EMSR851_08_pugoda_grading.zip             flood + damaged buildings/roads 5 Dec 2025 (Pleiades)
        EMS_DIR/ems_EMSR851_14_gampaha_base.zip               base layers only (buildings, roads), no flood product
        PROCESSED/c3_gampaha_boundary.gpkg                    (step 1)
        PROCESSED/c3_flood_nov2025_unosat.gpkg                (step 5, for comparison)
Output: PROCESSED/c3_ems_emsr851.gpkg  layers:
            aoi               mapped areas (footprints)
            flood_observed    flooded area / flood trace seen on the images, per product
            flood_depth       modelled depth bands (AOI02), with depth_min_m / depth_max_m
            flood_max_extent  maximum flood extent (AOI02 monitoring 1)
            buildings_damage  building points with damage grade (Malwana, Pugoda)
            roads_damage      road lines with damage grade (Malwana, Pugoda)
            buildings_base    building points by type around Gampaha town (AOI14)
        PROCESSED/clean_06_report.txt
All layers in EPSG:5235, clipped to Gampaha.

Usage (inside c3env):
    python clean_06_copernicus_ems.py EMS_DIR PROCESSED_FOLDER
"""
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.ops import unary_union
from shapely.validation import make_valid

CRS_OUT = "EPSG:5235"
SOURCE = "Copernicus Emergency Management Service, EMSR851"
PRODUCTS = {
    "ems_EMSR851_02_kelani_delineation.zip": ("AOI02 Kelani delineation", "2025-11-30"),
    "ems_EMSR851_02_kelani_delineation_monit1.zip": ("AOI02 Kelani monitoring 1", "2025-12-03"),
    "ems_EMSR851_07_malwana_grading.zip": ("AOI07 Malwana grading", "2025-12-04"),
    "ems_EMSR851_08_pugoda_grading.zip": ("AOI08 Pugoda grading", "2025-12-05"),
    "ems_EMSR851_14_gampaha_base.zip": ("AOI14 Gampaha base layers", "pre-event"),
}
DEPTH = {"Below 0.50": (0.0, 0.5), "0.50 to 1.00": (0.5, 1.0), "1.00 to 2.00": (1.0, 2.0),
         "2.00 to 4.00": (2.0, 4.0), "Above 4.00": (4.0, None)}


def polygons_only(g):
    if g is None or g.is_empty:
        return None
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    parts = [p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")]
    return unary_union(parts) if parts else None


def read_layer(zpath, key):
    """Read the shapefile whose name contains `key` from a zip; None if absent."""
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if n.endswith(".shp") and f"_{key}_" in n]
    if not names:
        return None
    gdf = gpd.read_file(f"zip://{zpath}!{names[0]}")
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    return gdf


def clip(gdf, outline, kind):
    if gdf is None or gdf.empty:
        return gdf
    gdf = gdf.copy()
    if kind == "polygon":
        gdf["geometry"] = gdf.geometry.apply(lambda g: polygons_only(make_valid(g)))
        gdf = gdf[gdf.geometry.notna()]
    gdf = gdf.to_crs(CRS_OUT)
    if kind == "point":
        return gdf[gdf.within(outline.union_all())]
    out = gpd.clip(gdf, outline)
    if kind == "polygon":
        out["geometry"] = out.geometry.apply(polygons_only)
    return out[out.geometry.notna() & ~out.geometry.is_empty]


def main(ems_dir, proc):
    ems_dir, proc = Path(ems_dir), Path(proc)
    lines = []

    def say(s=""):
        print(s, flush=True)
        lines.append(s)

    outline = gpd.read_file(proc / "c3_gampaha_boundary.gpkg").to_crs(CRS_OUT)
    layers = {k: [] for k in ["aoi", "flood_observed", "flood_depth", "flood_max_extent",
                              "buildings_damage", "roads_damage", "buildings_base"]}

    for fname, (product, date) in PRODUCTS.items():
        zp = ems_dir / fname
        say(f"===== {product} ({date})")
        if not zp.exists():
            say(f"    file not found: {fname}, skipped")
            continue

        def add(layer, gdf, kind, cols):
            g = clip(gdf, outline, kind)
            if g is None or g.empty:
                return g
            g = g[[c for c in cols if c in g.columns] + ["geometry"]].copy()
            g.insert(0, "product", product)
            g.insert(1, "image_date", date)
            g["source"] = SOURCE
            layers[layer].append(g)
            return g

        a = add("aoi", read_layer(zp, "areaOfInterestA"), "polygon", [])
        if a is not None and not a.empty:
            say(f"    mapped area inside Gampaha: {a.area.sum() / 1e6:.2f} km2")
        else:
            say("    mapped area does not reach Gampaha")

        f = add("flood_observed", read_layer(zp, "observedEventA"), "polygon", ["notation", "det_method"])
        if f is not None and not f.empty:
            for n, grp in f.groupby("notation"):
                say(f"    observed {n.lower()}: {unary_union(list(grp.geometry)).area / 1e6:.2f} km2")

        d = read_layer(zp, "floodDepthA")
        if d is not None:
            d["depth_min_m"] = d["value"].map(lambda v: DEPTH.get(v, (None, None))[0])
            d["depth_max_m"] = d["value"].map(lambda v: DEPTH.get(v, (None, None))[1])
            d = add("flood_depth", d, "polygon", ["value", "depth_min_m", "depth_max_m"])
            if d is not None and not d.empty:
                say("    modelled depth (km2 in Gampaha): " + ", ".join(
                    f"{v} m: {d.loc[d['value'] == v].area.sum() / 1e6:.2f}" for v in DEPTH if (d["value"] == v).any()))

        m = add("flood_max_extent", read_layer(zp, "maximumFloodExtentA"), "polygon", ["notation"])
        if m is not None and not m.empty:
            say(f"    maximum flood extent: {unary_union(list(m.geometry)).area / 1e6:.2f} km2")

        b = read_layer(zp, "builtUpP")
        if b is not None and "damage_gra" in b.columns:
            b = add("buildings_damage", b, "point", ["simplified", "damage_gra", "name"])
            if b is not None and not b.empty:
                say(f"    buildings graded in Gampaha: {len(b)} -> " +
                    ", ".join(f"{k}: {v}" for k, v in b["damage_gra"].value_counts().items()))
        elif b is not None:
            b = add("buildings_base", b, "point", ["simplified", "obj_type", "name"])
            if b is not None and not b.empty:
                say(f"    buildings (pre-event) in Gampaha: {len(b)} -> " +
                    ", ".join(f"{k}: {v}" for k, v in b["simplified"].value_counts().items()))

        r = read_layer(zp, "transportationL")
        if r is not None and "damage_gra" in r.columns:
            r = r[r.geom_type.isin(["LineString", "MultiLineString"])]
            r = add("roads_damage", r, "line", ["simplified", "damage_gra", "name"])
            if r is not None and not r.empty:
                km = r.assign(km=r.length / 1000).groupby("damage_gra")["km"].sum()
                say("    roads in Gampaha (km): " + ", ".join(f"{k}: {v:.1f}" for k, v in km.items()))

    # Merge and save
    out = proc / "c3_ems_emsr851.gpkg"
    say()
    say("Written layers:")
    merged = {}
    for name, parts in layers.items():
        if not parts:
            continue
        g = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=CRS_OUT)
        g.to_file(out, layer=name, driver="GPKG")
        merged[name] = g
        say(f"    {name:<18} {len(g)} features")

    # Compare with UNOSAT inside the area EMS mapped (fair comparison only there)
    unosat_p = proc / "c3_flood_nov2025_unosat.gpkg"
    if "flood_observed" in merged and "aoi" in merged and unosat_p.exists():
        aoi = unary_union(list(merged["aoi"][merged["aoi"]["product"] != "AOI14 Gampaha base layers"].geometry))
        fo = merged["flood_observed"]
        ems = unary_union(list(fo[fo["notation"] == "Flooded area"].geometry))
        uno = unary_union(list(gpd.read_file(unosat_p, layer="flood").to_crs(CRS_OUT).geometry)).intersection(aoi)
        inter = ems.intersection(uno).area / 1e6
        union = ems.union(uno).area / 1e6
        say()
        say(f"Comparison with UNOSAT inside the EMS-mapped area in Gampaha ({aoi.area / 1e6:.1f} km2):")
        say(f"    EMS observed flood (all dates): {ems.area / 1e6:.2f} km2")
        say(f"    UNOSAT flood:                   {uno.area / 1e6:.2f} km2")
        say(f"    Flooded in both:                {inter:.2f} km2  (agreement {100 * inter / union:.1f}%)")

    say()
    say(f"    {out}")
    say(f"    {proc / 'clean_06_report.txt'}")
    (proc / "clean_06_report.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
