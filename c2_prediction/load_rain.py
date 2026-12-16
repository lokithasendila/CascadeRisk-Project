"""
C2 loader: puts the IMERG and CHIRPS daily rainfall into the shared database (rain_daily).

Reads (from C2_dataset2_imerg_rainfall.zip and C2_dataset3_chirps_rainfall.zip, unzipped):
  imerg_daily_by_station.csv   date, station, imerg_cell_mm, imerg_3x3_mm, run
  imerg_daily_by_basin.csv     date, <one column per basin>
  chirps_daily_by_station.csv  date, station, chirps_cell_mm, chirps_box_mm, product
  chirps_daily_by_basin.csv    date, <one column per basin>

Safe to run again: existing rows are updated, nothing is duplicated.
Needs the stations table filled first (C1 load.py).

Usage
  python c2_prediction/load_rain.py --data data/clean/rainfall
"""
import argparse
import os
import sys
from pathlib import Path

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


def need(folder, name):
    p = folder / name
    if not p.exists():
        sys.exit(f"Missing {p}. Unzip the IMERG and CHIRPS zips into {folder}.")
    return p


def station_rows(folder, ids):
    im = pd.read_csv(need(folder, "imerg_daily_by_station.csv"), parse_dates=["date"])
    ch = pd.read_csv(need(folder, "chirps_daily_by_station.csv"), parse_dates=["date"])
    im = im.rename(columns={"imerg_cell_mm": "imerg_mm", "imerg_3x3_mm": "imerg_box_mm", "run": "imerg_run"})
    ch = ch.rename(columns={"chirps_cell_mm": "chirps_mm", "product": "chirps_product"})
    df = im.merge(ch, on=["date", "station"], how="outer")
    df["station"] = df["station"].astype(str).str.strip()
    missing = sorted(set(df["station"]) - set(ids))
    if missing:
        print(f"WARNING: {len(missing)} station(s) not in the stations table, skipped: {missing}")
    df = df[df["station"].isin(ids)]
    df["area_type"] = "station"
    df["area_id"] = df["station"].map(ids).astype(str)
    return df


def basin_rows(folder):
    def long(name, col):
        w = pd.read_csv(need(folder, name), parse_dates=["date"])
        return w.melt(id_vars="date", var_name="area_id", value_name=col)
    df = long("imerg_daily_by_basin.csv", "imerg_mm").merge(
        long("chirps_daily_by_basin.csv", "chirps_mm"), on=["date", "area_id"], how="outer")
    df["area_id"] = df["area_id"].astype(str).str.strip()
    df["area_type"] = "basin"
    return df


COLS = ["area_type", "area_id", "date", "imerg_mm", "imerg_box_mm", "chirps_mm",
        "chirps_box_mm", "imerg_run", "chirps_product"]


def clean(v):
    return None if pd.isna(v) else v


def main():
    ap = argparse.ArgumentParser(description="Load IMERG and CHIRPS daily rainfall into rain_daily")
    ap.add_argument("--data", default="data/clean/rainfall", help="folder with the 4 rainfall CSVs")
    folder = Path(ap.parse_args().data)

    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute("SELECT name, station_id FROM stations")
        ids = dict(cur.fetchall())
        if not ids:
            sys.exit("The stations table is empty. Run C1's load.py first.")

        df = pd.concat([station_rows(folder, ids), basin_rows(folder)], ignore_index=True)
        for c in COLS:
            if c not in df.columns:
                df[c] = None
        df["date"] = df["date"].dt.date

        cur.execute("""CREATE TEMP TABLE rain_in (area_type TEXT, area_id TEXT, day DATE,
                       imerg_mm REAL, imerg_box_mm REAL, chirps_mm REAL, chirps_box_mm REAL,
                       imerg_run TEXT, chirps_product TEXT) ON COMMIT DROP""")
        with cur.copy("COPY rain_in FROM STDIN") as copy:
            for row in df[COLS].itertuples(index=False):
                copy.write_row([clean(v) for v in row])
        cur.execute("""
            INSERT INTO rain_daily SELECT * FROM rain_in
            ON CONFLICT (area_type, area_id, day) DO UPDATE SET
                imerg_mm = EXCLUDED.imerg_mm, imerg_box_mm = EXCLUDED.imerg_box_mm,
                chirps_mm = EXCLUDED.chirps_mm, chirps_box_mm = EXCLUDED.chirps_box_mm,
                imerg_run = EXCLUDED.imerg_run, chirps_product = EXCLUDED.chirps_product
        """)
        cur.execute("""SELECT area_type, count(DISTINCT area_id), count(*), min(day), max(day)
                       FROM rain_daily GROUP BY area_type ORDER BY 1""")
        summary = cur.fetchall()

    print(f"rows in files: {len(df)}")
    for t, n, rows, d0, d1 in summary:
        print(f"rain_daily {t}: {n} areas, {rows} rows, {d0} to {d1}")


if __name__ == "__main__":
    main()
