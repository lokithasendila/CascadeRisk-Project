"""
C3 loader: puts the cleaned Gampaha GN divisions (boundaries + Census 2024) into
the shared database (gn_divisions).

Reads  c3_gn_gampaha_clean.gpkg, layer "gn" (made by clean_01_gn_census.py, EPSG:5235)
Writes gn_divisions, converted to EPSG:4326

Safe to run again: rows are updated by admin_code, nothing is duplicated.

Usage
  python c3_exposure/load_gn.py --gpkg data/clean/c3/c3_gn_gampaha_clean.gpkg
"""
import argparse
import os
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import psycopg
from shapely.geometry import MultiPolygon, Polygon

COLS = {  # our column <- column in the cleaned file
    "admin_code": "admin_code", "gn_no": "gnd_no", "gn_name": "gnd_name",
    "ds_name": "dsd_name", "population": "pop_total", "households": "households",
    "area_km2": "area_km2", "is_water": "is_water",
}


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


def as_multi(g):
    return MultiPolygon([g]) if isinstance(g, Polygon) else g


def val(v):
    if pd.isna(v):
        return None
    return v.item() if hasattr(v, "item") else v


def main():
    ap = argparse.ArgumentParser(description="Load Gampaha GN divisions into gn_divisions")
    ap.add_argument("--gpkg", default="data/clean/c3/c3_gn_gampaha_clean.gpkg")
    ap.add_argument("--layer", default="gn")
    args = ap.parse_args()
    if not Path(args.gpkg).exists():
        sys.exit(f"Missing {args.gpkg}. Download it from Drive: CascadeRisk data/C3/processed.")

    gdf = gpd.read_file(args.gpkg, layer=args.layer)
    missing = [src for src in COLS.values() if src not in gdf.columns]
    if missing:
        sys.exit(f"Columns not found: {missing}. Columns in the file: {list(gdf.columns)}")
    if gdf.crs is None:
        sys.exit("The file has no coordinate system. It should be EPSG:5235.")

    gdf = gdf.to_crs("EPSG:4326")
    gdf["geometry"] = gdf.geometry.make_valid().apply(as_multi)
    bad = gdf[~gdf.geometry.geom_type.eq("MultiPolygon")]
    if len(bad):
        sys.exit(f"{len(bad)} shapes are not polygons after repair (admin_code {list(bad['admin_code'])[:5]}).")
    gdf["admin_code"] = pd.to_numeric(gdf["admin_code"], errors="coerce").fillna(0).astype(int)
    if gdf["admin_code"].duplicated().any():
        sys.exit(f"Duplicate admin_code values: {sorted(gdf.loc[gdf['admin_code'].duplicated(), 'admin_code'])[:5]}")

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        for r in gdf.itertuples(index=False):
            d = r._asdict()
            cur.execute(
                """
                INSERT INTO gn_divisions (admin_code, gn_no, gn_name, ds_name, population,
                                          households, area_km2, is_water, geom)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, ST_GeomFromWKB(%s, 4326))
                ON CONFLICT (admin_code) DO UPDATE SET
                    gn_no = EXCLUDED.gn_no, gn_name = EXCLUDED.gn_name, ds_name = EXCLUDED.ds_name,
                    population = EXCLUDED.population, households = EXCLUDED.households,
                    area_km2 = EXCLUDED.area_km2, is_water = EXCLUDED.is_water, geom = EXCLUDED.geom
                """,
                [val(d[COLS[k]]) if k != "admin_code" else int(d["admin_code"])
                 for k in ["admin_code", "gn_no", "gn_name", "ds_name", "population", "households", "area_km2"]]
                + [bool(val(d["is_water"])), d["geometry"].wkb],
            )
        cur.execute("""SELECT count(*), count(*) FILTER (WHERE is_water), sum(population), sum(households),
                              round(sum(ST_Area(ST_Transform(geom, 5235)))::numeric / 1e6, 1)
                       FROM gn_divisions""")
        n, water, pop, hh, km2 = cur.fetchone()

    print(f"gn_divisions: {n} rows ({water} water), population {pop:,}, households {hh:,}, area {km2} km2")


if __name__ == "__main__":
    main()
