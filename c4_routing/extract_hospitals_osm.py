"""
Step 2a - Extract hospitals in Gampaha from the Geofabrik Sri Lanka .pbf
(no Overpass servers needed, same file used for the road network).

Run from the project root (venv active):
    python extract_hospitals_osm.py

Outputs (raw/osm/):
    gampaha_hospitals_osm.geojson   one point per hospital (buildings -> centre point)
    gampaha_hospitals_osm.csv       same, as a table to open in Excel
"""

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyrosm

OUT_DIR = Path("raw/osm")
PBF = OUT_DIR / "sri-lanka-latest.osm.pbf"
BOUNDARY = OUT_DIR / "gampaha_boundary.gpkg"

# Tag columns worth keeping (if present in the data)
KEEP = ["name", "name:en", "name:si", "amenity", "healthcare", "operator",
        "operator:type", "beds", "emergency", "addr:city", "addr:street", "phone", "website"]


def get_boundary():
    """Gampaha outline: reuse the saved file, or re-download it from Nominatim if missing."""
    if BOUNDARY.exists():
        print(f"Using saved boundary: {BOUNDARY}")
        return gpd.read_file(BOUNDARY).to_crs("EPSG:4326")
    import osmnx as ox
    print(f"{BOUNDARY} not found - downloading the Gampaha outline again...")
    boundary = ox.geocode_to_gdf("Gampaha District, Sri Lanka")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    boundary.to_file(BOUNDARY, driver="GPKG")
    return boundary


def guess_ownership(row):
    """government / private / unknown, from OSM tags first, then the name."""
    op_type = str(row.get("operator:type") or "").lower()
    if op_type in ("government", "public"):
        return "government"
    if op_type in ("private", "commercial"):
        return "private"
    text = " ".join(str(row.get(c) or "") for c in ("name", "name:en", "operator")).lower()
    gov_words = ["base hospital", "divisional hospital", "district general", "general hospital",
                 "teaching hospital", "ministry of health", "government", "pmcu", "primary medical care",
                 "rural hospital", "national hospital", "provincial"]
    pvt_words = ["(pvt)", "pvt", "private", "nursing home", "ltd", "medicare", "hemas", "asiri",
                 "nawaloka", "durdans", "lanka hospitals"]
    if any(w in text for w in gov_words):
        return "government"
    if any(w in text for w in pvt_words):
        return "private"
    return "unknown"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--pbf", default=str(PBF))
    p.add_argument("--no-boundary", action="store_true", help="testing only")
    args = p.parse_args()

    if not Path(args.pbf).exists():
        raise SystemExit(f"Can't find {args.pbf}. Run this from the folder that contains raw\\osm\\, "
                         f"or pass --pbf with the file's location.")

    if args.no_boundary:
        boundary, bbox = None, None
    else:
        boundary = get_boundary()
        bbox = boundary.geometry.union_all()

    osm = pyrosm.OSM(args.pbf, bounding_box=bbox)
    print("Reading hospitals from the .pbf ...")
    # amenity=hospital is the main tag; healthcare=hospital catches ones tagged the newer way
    gdf = osm.get_data_by_custom_criteria(
        custom_filter={"amenity": ["hospital"], "healthcare": ["hospital"]},
        filter_type="keep",
        keep_nodes=True, keep_ways=True, keep_relations=True,
    )
    if gdf is None or gdf.empty:
        raise SystemExit("No hospitals found - check the .pbf path and boundary file.")

    gdf = gdf.set_crs("EPSG:4326", allow_override=True)

    # Buildings/compounds are polygons -> use a point inside each one
    gdf["geometry"] = gdf.geometry.representative_point()

    # Keep only points actually inside the district (bbox clip can include edges)
    if boundary is not None:
        gdf = gdf[gdf.within(bbox)].copy()

    # Same hospital mapped as both a point and a building -> keep one
    gdf = gdf.sort_values("osm_type", key=lambda s: s.map({"way": 0, "relation": 1, "node": 2}))
    gdf["_name_key"] = gdf["name"].fillna("").str.lower().str.strip()
    proj = gdf.to_crs(32644)
    gdf["_cell"] = (proj.geometry.x // 150).astype(int).astype(str) + "_" + \
                   (proj.geometry.y // 150).astype(int).astype(str)
    named = gdf[gdf["_name_key"] != ""].drop_duplicates(["_name_key", "_cell"])
    gdf = pd.concat([named, gdf[gdf["_name_key"] == ""]])

    cols = ["id", "osm_type"] + [c for c in KEEP if c in gdf.columns] + ["geometry"]
    out = gdf[cols].rename(columns={"id": "osm_id"}).copy()
    out["ownership"] = out.apply(guess_ownership, axis=1)
    out["lat"] = out.geometry.y.round(6)
    out["lon"] = out.geometry.x.round(6)
    out["source"] = "osm"
    out = out.reset_index(drop=True)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out.to_file(OUT_DIR / "gampaha_hospitals_osm.geojson", driver="GeoJSON")
    out.drop(columns="geometry").to_csv(OUT_DIR / "gampaha_hospitals_osm.csv", index=False,
                                        encoding="utf-8-sig")  # utf-8-sig so Excel shows Sinhala

    print(f"\nFound {len(out)} hospitals")
    print(f"  without a name: {out['name'].isna().sum()}")
    print("  ownership guess:", out["ownership"].value_counts().to_dict())
    print(f"Saved {OUT_DIR / 'gampaha_hospitals_osm.geojson'} and .csv")


if __name__ == "__main__":
    main()
