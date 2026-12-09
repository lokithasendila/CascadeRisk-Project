"""
Build the Gampaha drivable road graph from the Geofabrik Sri Lanka .pbf file
(no Overpass servers needed).

Before running:
  1. Download https://download.geofabrik.de/asia/sri-lanka-latest.osm.pbf in your browser
  2. Put it in raw/osm/sri-lanka-latest.osm.pbf
  3. pip install pyrosm osmnx

Run from the project root:
    python build_graph_from_pbf.py
"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import osmnx as ox
import pyrosm

OUT_DIR = Path("raw/osm")
PLACE = "Gampaha District, Sri Lanka"
OFFICIAL_AREA_KM2 = 1387  # Gampaha District land area (Dept. of Census and Statistics)


def get_boundary(gn_file=None):
    """District polygon.
    Preferred: dissolve Inzith's GN divisions (land only, lagoon removed) -> exact Gampaha land.
    Fallback: saved outline, else Nominatim."""
    path = OUT_DIR / "gampaha_boundary.gpkg"
    if gn_file:
        gn = gpd.read_file(gn_file).to_crs("EPSG:4326")
        if "admin_code" in gn.columns:
            gn = gn[gn["admin_code"].astype(str) != "0"]   # drop Negombo lagoon water polygon
        boundary = gpd.GeoDataFrame({"name": ["Gampaha District (dissolved GN divisions)"]},
                                    geometry=[gn.geometry.make_valid().union_all()], crs="EPSG:4326")
        boundary.to_file(path, driver="GPKG")
        print(f"Boundary from {len(gn)} GN divisions in {gn_file}")
        return boundary
    if path.exists():
        print(f"Using saved boundary: {path}")
        return gpd.read_file(path).to_crs("EPSG:4326")
    print(f"Geocoding boundary for: {PLACE}")
    boundary = ox.geocode_to_gdf(PLACE)
    boundary.to_file(path, driver="GPKG")
    return boundary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pbf", default=str(OUT_DIR / "sri-lanka-latest.osm.pbf"))
    parser.add_argument("--gn", default=None,
                        help="GN divisions GeoJSON (Inzith's gn_gampaha.geojson) to build the boundary from")
    parser.add_argument("--no-boundary", action="store_true",
                        help="testing only: use the whole .pbf instead of clipping to Gampaha")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pbf = Path(args.pbf)
    if not pbf.exists():
        raise SystemExit(f"Can't find {pbf}. Download it from Geofabrik and put it there.")

    # 1. Boundary polygon used to cut Gampaha out of the national file
    if args.no_boundary:
        boundary, polygon = None, None
    else:
        boundary = get_boundary(args.gn)
        polygon = boundary.geometry.union_all()

    # 2. Read only the roads inside the polygon from the .pbf
    print("Reading roads from the .pbf (1-3 minutes)...")
    osm = pyrosm.OSM(str(pbf), bounding_box=polygon)
    nodes, edges = osm.get_network(network_type="driving", nodes=True)
    print(f"  read {len(nodes):,} nodes and {len(edges):,} road segments")

    # 3. Convert to an OSMnx-style graph and simplify it (merge segments between junctions)
    G = osm.to_graph(nodes, edges, graph_type="networkx", osmnx_compatible=True)
    G.graph["simplified"] = False  # pyrosm marks it simplified, but it isn't yet
    # Clean pyrosm attributes into plain OSMnx-style values:
    # drop fields OSMnx doesn't use (it rebuilds geometry from node coordinates)
    # and where pyrosm gives a list, keep the first value.
    drop = {"geometry", "u", "v", "tags", "timestamp", "version", "visible", "osm_type", "changeset"}
    for _, _, d in G.edges(data=True):
        for k in list(d):
            if k in drop:
                del d[k]
            elif isinstance(d[k], (list, tuple, set)):
                vals = list(d[k])
                d[k] = vals[0] if vals else None
            if k in d and d[k] is None:
                del d[k]
    for _, d in G.nodes(data=True):
        for k in list(d):
            if k in drop or d[k] is None or isinstance(d[k], (list, dict, tuple, set)):
                del d[k]
    G = ox.simplify_graph(G)
    G = ox.truncate.largest_component(G, strongly=False)

    # 4. Speeds and travel times for time-based routing
    G = ox.add_edge_speeds(G)
    G = ox.add_edge_travel_times(G)

    # 5. Save
    ox.save_graphml(G, OUT_DIR / "gampaha_drive.graphml")
    ox.save_graph_geopackage(G, OUT_DIR / "gampaha_drive.gpkg")
    fig, ax = ox.plot_graph(G, node_size=0, edge_linewidth=0.3, show=False, close=False,
                            bgcolor="white", edge_color="#333333")
    fig.savefig(OUT_DIR / "gampaha_drive_preview.png", dpi=200, bbox_inches="tight")

    # 6. Stats + metadata
    G_proj = ox.project_graph(G)
    area_m2 = None
    if boundary is not None:
        area_m2 = float(ox.projection.project_gdf(boundary).area.iloc[0])
    stats = ox.basic_stats(G_proj, area=area_m2)

    pbf_modified = datetime.fromtimestamp(pbf.stat().st_mtime, timezone.utc)
    meta = {
        "source": "OpenStreetMap contributors (ODbL), Geofabrik Sri Lanka extract",
        "source_url": f"https://download.geofabrik.de/asia/sri-lanka/{pbf.name}",
        "pbf_file": pbf.name,
        "pbf_size_mb": round(pbf.stat().st_size / 1e6, 1),
        "pbf_downloaded_at_utc": pbf_modified.isoformat(timespec="seconds"),
        "graph_built_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "clipped_to": None if boundary is None else PLACE,
        "network_type": "driving (pyrosm)",
        "pyrosm_version": pyrosm.__version__,
        "osmnx_version": ox.__version__,
        "nodes": G.number_of_nodes(),
        "edges": G.number_of_edges(),
        # edge length counts two-way roads twice (one edge per direction);
        # street length counts each physical road once
        "total_edge_length_km": round(stats["edge_length_total"] / 1000, 1),
        "total_street_length_km": round(stats["street_length_total"] / 1000, 1),
        "intersection_count": stats.get("intersection_count"),
    }
    if area_m2:
        street_km = stats["street_length_total"] / 1000
        # OSM boundary polygon includes some sea along the coast, so also report
        # density against the official land area
        meta["boundary_polygon_area_km2"] = round(area_m2 / 1e6, 1)
        meta["official_land_area_km2"] = OFFICIAL_AREA_KM2
        meta["boundary_source"] = args.gn or "saved outline / Nominatim"
        meta["street_density_km_per_km2"] = round(street_km / (area_m2 / 1e6 if args.gn else OFFICIAL_AREA_KM2), 2)

    with open(OUT_DIR / "download_metadata.json", "w") as f:
        json.dump(meta, f, indent=2)

    print("\nDone.")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
