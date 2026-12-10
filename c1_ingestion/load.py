"""
C1 loader: puts C1's clean data into the shared PostGIS database.

Loads
  1. stations   <- clean/gis/stations.csv  (+ latest thresholds from gauge_history.csv)
  2. gauge_obs  <- clean/gauge_history.csv

Safe to run again: stations are updated by name, readings already in the
database are skipped.

Usage
  python c1_ingestion/load.py --data data/clean
  (reads DATABASE_URL from .env or the environment)
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd
import psycopg

EXCLUDE = {"Ampara", "Thambuththegama"}     # gap_report verdict: exclude

# Possible column names in stations.csv -> our name
STATION_COLS = {
    "name":     ["station", "name", "station_name", "gauge"],
    "basin":    ["basin", "basin_name"],
    "district": ["district", "district_name"],
    "lat":      ["latitude", "lat", "y"],
    "lon":      ["longitude", "lon", "lng", "x"],
    "alert_m":  ["alert_level_m", "alert_m", "alert_level"],
    "minor_m":  ["minor_flood_level_m", "minor_m", "minor_flood_level"],
    "major_m":  ["major_flood_level_m", "major_m", "major_flood_level"],
}


def database_url():
    """DATABASE_URL from the environment, or from a .env file in the project root."""
    url = os.getenv("DATABASE_URL") #getting by the env file 
    env = Path(__file__).resolve().parents[1] / ".env"
    if not url and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("DATABASE_URL="):
                url = line.split("=", 1)[1].strip()
    if not url:
        sys.exit("DATABASE_URL not set. Copy .env.example to .env first.")
    return url


def pick(df, wanted, required=True):
    """Find which of the possible column names this file uses."""
    for c in STATION_COLS[wanted]:
        if c in df.columns:
            return c
    if required:
        sys.exit(f"stations.csv has no column for '{wanted}'. Columns found: {list(df.columns)}")
    return None


def build_stations(data_dir, history):
    st = pd.read_csv(data_dir / "gis" / "stations.csv")
    out = pd.DataFrame({
        "name": st[pick(st, "name")].astype(str).str.strip(),
        "lat": st[pick(st, "lat")],
        "lon": st[pick(st, "lon")],
    })
    for col in ["basin", "district", "alert_m", "minor_m", "major_m"]:
        src = pick(st, col, required=False)
        out[col] = st[src] if src else None

    # Thresholds recorded with the latest reading are more up to date than the
    # station table (C1 found 30 stations out of date), so use them when present.
    latest = (history.dropna(subset=["alert_level_m"])
                     .sort_values("observation_time")
                     .groupby("station")
                     .last()[["alert_level_m", "minor_flood_level_m", "major_flood_level_m"]])
    for ours, theirs in [("alert_m", "alert_level_m"), ("minor_m", "minor_flood_level_m"),
                         ("major_m", "major_flood_level_m")]:
        out[ours] = out["name"].map(latest[theirs]).fillna(out[ours])

    out["usable"] = ~out["name"].isin(EXCLUDE)
    return out


def none_if_nan(v):
    return None if pd.isna(v) else v


def load_stations(cur, stations):
    for r in stations.itertuples(index=False):
        cur.execute(
            """
            INSERT INTO stations (name, basin, district, alert_m, minor_m, major_m, usable, geom)
            VALUES (%s, %s, %s, %s, %s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326))
            ON CONFLICT (name) DO UPDATE SET
                basin = EXCLUDED.basin, district = EXCLUDED.district,
                alert_m = EXCLUDED.alert_m, minor_m = EXCLUDED.minor_m, major_m = EXCLUDED.major_m,
                usable = EXCLUDED.usable, geom = EXCLUDED.geom
            """,
            (r.name, none_if_nan(r.basin), none_if_nan(r.district), none_if_nan(r.alert_m),
             none_if_nan(r.minor_m), none_if_nan(r.major_m), bool(r.usable), r.lon, r.lat),
        )
    cur.execute("SELECT name, station_id FROM stations")
    return dict(cur.fetchall())


def load_readings(cur, history, ids):
    missing = sorted(set(history["station"]) - set(ids))
    if missing:
        print(f"WARNING: {len(missing)} station(s) not in stations.csv, their readings are skipped: {missing}")
    h = history[history["station"].isin(ids)].copy()
    h["station_id"] = h["station"].map(ids)

    cur.execute("""
        CREATE TEMP TABLE obs_in (
            station_id INTEGER, obs_time TIMESTAMP, water_level_m REAL, rainfall_mm REAL,
            flood_status TEXT, quality_flag TEXT, alert_m REAL, minor_m REAL, major_m REAL,
            source TEXT) ON COMMIT DROP
    """)
    cols = ["station_id", "observation_time", "water_level_m", "rainfall_mm", "flood_status",
            "quality_flag", "alert_level_m", "minor_flood_level_m", "major_flood_level_m", "source"]
    with cur.copy("COPY obs_in FROM STDIN") as copy:
        for row in h[cols].itertuples(index=False):
            copy.write_row([none_if_nan(v) for v in row])

    cur.execute("""
        INSERT INTO gauge_obs (station_id, obs_time, water_level_m, rainfall_mm, flood_status,
                               quality_flag, alert_m, minor_m, major_m, source)
        SELECT station_id, obs_time, water_level_m, rainfall_mm, flood_status,
               quality_flag, alert_m, minor_m, major_m, source
        FROM obs_in
        ON CONFLICT (station_id, obs_time) DO NOTHING
    """)
    return len(h), cur.rowcount


def main():
    ap = argparse.ArgumentParser(description="Load C1 clean data into PostGIS")
    ap.add_argument("--data", default="data/clean", help="C1 clean folder (has gauge_history.csv and gis/)")
    args = ap.parse_args()
    data_dir = Path(args.data)

    history = pd.read_csv(data_dir / "gauge_history.csv", parse_dates=["observation_time"])
    history["station"] = history["station"].astype(str).str.strip()
    for c in ["flood_status", "quality_flag"]:
        history[c] = history[c].where(history[c].notna() & (history[c].astype(str).str.strip() != ""))

    stations = build_stations(data_dir, history)

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        ids = load_stations(cur, stations)
        read, added = load_readings(cur, history, ids)
        cur.execute("SELECT count(*), min(obs_time), max(obs_time) FROM gauge_obs")
        total, first, last = cur.fetchone()

    print(f"stations: {len(ids)} in database ({(~stations['usable']).sum()} marked not usable)")
    print(f"readings: {read} in file, {added} new, {read - added} already there")
    print(f"gauge_obs now holds {total} readings, {first} to {last}")


if __name__ == "__main__":
    main()
