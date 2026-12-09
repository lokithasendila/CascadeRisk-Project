"""
C3 cleaning step 7: schools as a stand-in for flood shelters (no public shelter list exists).

Source: HDX / HOTOSM Sri Lanka education facilities (OpenStreetMap, ODbL).

OSM maps a school in different ways: a site outline (amenity=school), a single point, and/or
separate outlines for each building (building=school). This step turns them into ONE point per school:
  1. keep features inside Gampaha
  2. sites   = features tagged amenity (school, college, university, kindergarten, ...)
  3. drop points and buildings that lie inside a site outline (they are part of that site)
  4. group the remaining loose buildings that are within 30 m of each other into one site
  5. one point per site (inside the outline), with its type, name, area and GN division

Input : RAW/schools_osm_geojson.zip           (education_facilities.geojson inside)
        PROCESSED/c3_gampaha_boundary.gpkg, PROCESSED/c3_gn_gampaha_clean.gpkg   (step 1)
Output: PROCESSED/c3_schools_gampaha.gpkg   layers: schools (points), school_sites (outlines, where mapped)
        PROCESSED/c3_schools_gampaha.csv
        PROCESSED/clean_07_report.txt

Usage (inside c3env):
    python clean_07_schools.py RAW_FOLDER PROCESSED_FOLDER
"""
import sys
import zipfile
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.validation import make_valid

CRS_OUT = "EPSG:5235"
SOURCE = "OpenStreetMap via HDX/HOTOSM education facilities (ODbL)"
GROUP_M = 30  # loose buildings closer than this are one school
SITE_TYPES = {"school", "college", "university", "kindergarten", "language_school",
              "music_school", "driving_school", "training", "research_institute"}


def clean_name(row):
    for c in ("name_en", "name", "name_latin", "name_si", "name_ta"):
        v = row.get(c)
        if isinstance(v, str) and v.strip() and v.strip().lower() != "nan":
            return v.strip()
    return None


def main(raw, proc):
    raw, proc = Path(raw), Path(proc)
    lines = []

    def say(s=""):
        print(s, flush=True)
        lines.append(s)

    zp = raw / "schools_osm_geojson.zip"
    with zipfile.ZipFile(zp) as z:
        inner = [n for n in z.namelist() if n.endswith(".geojson")][0]
    gdf = gpd.read_file(f"zip://{zp}!{inner}")
    if gdf.crs is None:
        gdf = gdf.set_crs("EPSG:4326")
    say(f"Read {len(gdf)} education features for Sri Lanka")

    outline = gpd.read_file(proc / "c3_gampaha_boundary.gpkg").to_crs(CRS_OUT)
    gdf["geometry"] = gdf.geometry.apply(lambda g: make_valid(g) if g is not None and not g.is_valid else g)
    gdf = gdf[gdf.geometry.notna()].to_crs(CRS_OUT)
    gdf = gdf[gdf.intersects(outline.union_all())].copy()
    say(f"Inside Gampaha: {len(gdf)} features "
        f"({(gdf.geom_type == 'Point').sum()} points, {(gdf.geom_type != 'Point').sum()} outlines)")

    gdf["name_clean"] = gdf.apply(clean_name, axis=1)
    amen = gdf["amenity"].astype(str).str.lower()
    is_site = amen.isin(SITE_TYPES)
    sites_poly = gdf[is_site & gdf.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    sites_pt = gdf[is_site & (gdf.geom_type == "Point")].copy()
    loose = gdf[~is_site].copy()  # usually building=school outlines without amenity
    say(f"    site outlines: {len(sites_poly)}, site points: {len(sites_pt)}, "
        f"building-only features: {len(loose)}")

    # Drop points and buildings that sit inside a site outline
    def outside_sites(df):
        if df.empty or sites_poly.empty:
            return df
        rep = df.copy()
        rep["geometry"] = rep.representative_point()
        hit = gpd.sjoin(rep[["geometry"]], sites_poly[["geometry"]], predicate="within", how="inner").index.unique()
        return df.drop(index=hit)

    n_pt, n_loose = len(sites_pt), len(loose)
    sites_pt = outside_sites(sites_pt)
    loose = outside_sites(loose)
    say(f"    removed as part of a mapped site: {n_pt - len(sites_pt)} points, {n_loose - len(loose)} buildings")

    # Group loose buildings/points that are close together into one site
    groups = []
    if not loose.empty:
        buf = loose.buffer(GROUP_M / 2).union_all()
        clusters = gpd.GeoDataFrame(geometry=list(getattr(buf, "geoms", [buf])), crs=CRS_OUT)
        clusters["cid"] = range(len(clusters))
        lj = gpd.sjoin(loose, clusters, predicate="intersects", how="left")
        for cid, grp in lj.groupby("cid"):
            geom = grp.union_all()
            names = [n for n in grp["name_clean"].dropna()]
            groups.append({"name": max(set(names), key=names.count) if names else None,
                           "kind": "building only (no site tag)", "n_osm_features": len(grp),
                           "osm_ids": ";".join(grp["id"].astype(str)), "geometry": geom})
    say(f"    loose buildings grouped into {len(groups)} sites (within {GROUP_M} m)")

    rows = []
    for _, r in sites_poly.iterrows():
        rows.append({"name": r["name_clean"], "kind": r["amenity"], "n_osm_features": 1,
                     "osm_ids": str(r["id"]), "geometry": r.geometry})
    for _, r in sites_pt.iterrows():
        rows.append({"name": r["name_clean"], "kind": r["amenity"], "n_osm_features": 1,
                     "osm_ids": str(r["id"]), "geometry": r.geometry})
    rows += groups
    sites = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_OUT)
    sites["mapped_as"] = sites.geom_type.map(lambda t: "point" if t == "Point" else "outline")
    sites["site_area_m2"] = sites.area.round(0)
    sites.loc[sites["mapped_as"] == "point", "site_area_m2"] = None

    # One point per school, attached to its GN division
    pts = sites.copy()
    pts["geometry"] = pts.representative_point()
    pts = pts[pts.within(outline.union_all())]
    gn = gpd.read_file(proc / "c3_gn_gampaha_clean.gpkg").to_crs(CRS_OUT)
    pts = gpd.sjoin(pts, gn[["admin_code", "gnd_name", "dsd_name", "geometry"]], predicate="within", how="left")
    pts = pts.drop(columns="index_right")
    pts.insert(0, "school_id", [f"C3S{i:04d}" for i in range(1, len(pts) + 1)])
    pts["source"] = SOURCE
    sites = sites.loc[pts.index]
    sites.insert(0, "school_id", pts["school_id"].values)

    say()
    say(f"Schools (one point each) in Gampaha: {len(pts)}")
    for k, v in pts["kind"].value_counts().items():
        say(f"    {k}: {v}")
    say(f"Named: {pts['name'].notna().sum()}, unnamed: {pts['name'].isna().sum()}")
    say(f"Mapped as outline: {(pts['mapped_as'] == 'outline').sum()}, as point only: {(pts['mapped_as'] == 'point').sum()}")
    say(f"Not inside any GN division: {pts['admin_code'].isna().sum()}")
    per_ds = pts.groupby("dsd_name").size().sort_values(ascending=False)
    say("Per DS division: " + ", ".join(f"{k} {v}" for k, v in per_ds.items()))
    gn_with = pts["admin_code"].nunique()
    say(f"GN divisions with at least one school: {gn_with} of {int((~gn['is_water']).sum())}")
    dup_names = pts[pts["name"].notna()].groupby("name").size()
    dup_names = dup_names[dup_names > 1]
    if len(dup_names):
        say(f"Names used by more than one site ({len(dup_names)}; may be different schools with generic names "
            f"or one school split in OSM): " + ", ".join(f"{k} x{v}" for k, v in dup_names.head(10).items()))

    out = proc / "c3_schools_gampaha.gpkg"
    pts.to_file(out, layer="schools", driver="GPKG")
    sites[sites["mapped_as"] == "outline"].to_file(out, layer="school_sites", driver="GPKG")
    pts.drop(columns="geometry").assign(x=pts.geometry.x.round(1), y=pts.geometry.y.round(1)).to_csv(
        proc / "c3_schools_gampaha.csv", index=False)
    say()
    say("Written:")
    say(f"    {out}  (layers: schools, school_sites)")
    say(f"    {proc / 'c3_schools_gampaha.csv'}")
    say(f"    {proc / 'clean_07_report.txt'}")
    say()
    say("Note: OSM coverage is uneven; schools missing from OSM are missing here. No capacity data in the source.")
    (proc / "clean_07_report.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
