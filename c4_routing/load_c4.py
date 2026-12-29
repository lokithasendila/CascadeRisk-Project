"""
C4 loader: puts the Gampaha hospitals and road network into the shared database.

Reads
  gampaha_hospitals_clean.geojson   (made by clean_hospitals.py)
  gampaha_drive.gpkg, layer "edges" (made by build_graph_from_pbf.py, OSMnx)
Writes
  facilities, road_edges   (EPSG:4326)

Safe to run again: rows are updated, nothing is duplicated.
Routing itself still uses gampaha_drive.graphml; road_edges is for the map,
the API and finding flooded roads with PostGIS.

Usage
  python c4_routing/load_c4.py --data data/clean/c4
"""
import argparse
import os
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import psycopg


def database_url():
    url = os.getenv("DATABASE_URL")
    env = Path(__file__).resolve().parents[1] / ".env"
    if not url and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("DATABASE_URL="):
                url = line.split("=", 1)[1].strip()
    if not url:
        sys.exit("DATABASE_URL not set. Copy .env.example to .env first.")
    return url


def val(v):
    if v is None or (not isinstance(v, (list, tuple)) and pd.isna(v)):
        return None
    if isinstance(v, (list, tuple)):
        return ", ".join(map(str, v))
    return v.item() if hasattr(v, "item") else v


def need(path, cols, gdf):
    missing = [c for c in cols if c not in gdf.columns]
    if missing:
        sys.exit(f"{path}: columns not found {missing}. Columns in the file: {list(gdf.columns)}")


def load_facilities(cur, path):
    h = gpd.read_file(path).to_crs("EPSG:4326")
    need(path, ["name", "facility_type", "ownership", "use_for_routing", "road_node"], h)
    for r in h.itertuples(index=False):
        osm = val(getattr(r, "osm_id", None))
        cur.execute(
            """
            INSERT INTO facilities (osm_id, name, type, ownership, use_for_routing,
                                    road_node, road_snap_m, geom)
            VALUES (%s, %s, %s, %s, %s, %s, %s, ST_GeomFromWKB(%s, 4326))
            ON CONFLICT (name) DO UPDATE SET
                osm_id = EXCLUDED.osm_id, type = EXCLUDED.type, ownership = EXCLUDED.ownership,
                use_for_routing = EXCLUDED.use_for_routing, road_node = EXCLUDED.road_node,
                road_snap_m = EXCLUDED.road_snap_m, geom = EXCLUDED.geom
            """,
            (int(osm) if osm is not None else None, r.name, val(r.facility_type), val(r.ownership),
             bool(val(r.use_for_routing)), int(val(r.road_node)) if val(r.road_node) is not None else None,
             val(getattr(r, "road_snap_m", None)), r.geometry.wkb),
        )
    return len(h), int(h["use_for_routing"].astype(bool).sum())


def load_edges(cur, path):
    e = gpd.read_file(path, layer="edges").to_crs("EPSG:4326")
    need(path, ["u", "v", "key", "length", "travel_time"], e)
    for c in ["name", "highway", "speed_kph"]:
        if c not in e.columns:
            e[c] = None
    cur.execute("""CREATE TEMP TABLE edges_in (u BIGINT, v BIGINT, key INTEGER, name TEXT, highway TEXT,
                   length_m REAL, speed_kph REAL, travel_time_s REAL, wkb BYTEA) ON COMMIT DROP""")
    with cur.copy("COPY edges_in FROM STDIN") as copy:
        for r in e.itertuples(index=False):
            copy.write_row([int(r.u), int(r.v), int(r.key), val(r.name), val(r.highway),
                            val(r.length), val(r.speed_kph), val(r.travel_time), r.geometry.wkb])
    cur.execute("""
        INSERT INTO road_edges (u, v, key, name, highway, length_m, speed_kph, travel_time_s, geom)
        SELECT u, v, key, name, highway, length_m, speed_kph, travel_time_s, ST_GeomFromWKB(wkb, 4326)
        FROM edges_in
        ON CONFLICT (u, v, key) DO UPDATE SET
            name = EXCLUDED.name, highway = EXCLUDED.highway, length_m = EXCLUDED.length_m,
            speed_kph = EXCLUDED.speed_kph, travel_time_s = EXCLUDED.travel_time_s, geom = EXCLUDED.geom
    """)
    return len(e)


def main():
    ap = argparse.ArgumentParser(description="Load C4 hospitals and road edges into PostGIS")
    ap.add_argument("--data", default="data/clean/c4",
                    help="folder with gampaha_hospitals_clean.geojson and gampaha_drive.gpkg")
    d = Path(ap.parse_args().data)
    hosp, gpkg = d / "gampaha_hospitals_clean.geojson", d / "gampaha_drive.gpkg"
    for p in (hosp, gpkg):
        if not p.exists():
            sys.exit(f"Missing {p}. Download it from Drive: CascadeRisk data/C4/processed.")

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        n_fac, n_route = load_facilities(cur, hosp)
        n_edges = load_edges(cur, gpkg)
        cur.execute("""SELECT count(*), round(sum(length_m)::numeric / 1000, 1),
                              count(DISTINCT u) FROM road_edges""")
        e_total, km, nodes = cur.fetchone()

    print(f"facilities: {n_fac} loaded ({n_route} used for routing)")
    print(f"road_edges: {n_edges} in file, {e_total} in database, {km} km, {nodes} start nodes")


if __name__ == "__main__":
    main()
