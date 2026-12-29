"""
C1 live loader: puts new readings from the hourly collector into gauge_obs.

The collector (GitHub Actions) saves one CSV per station on the `data` branch.
GitHub's computers cannot reach our Docker database, so this script reads those
CSVs on a laptop and inserts only the readings that are not in gauge_obs yet.

The cleaning rules are the SAME as reconcile.py, so old and new data match:
  - feet stations (e.g. Nagalagam Street) are converted to metres
  - rainfall above 250 mm in one hour is an entry error -> set to empty
  - two readings of one station less than 10 minutes apart -> keep the later one
  - thresholds come from the reading; if blank, the station's latest saved ones;
    thresholds out of order (alert > minor > major) -> the station's saved ones
  - impossible: level above 50 m or below -10 m -> level set to empty
  - suspect:    more than 1.5 m from the median of the station's readings in a
                12 h window (needs 5+ readings). Value is KEPT.
  - flood_status from the thresholds: major / minor / alert / normal

Safe to run again: readings already in gauge_obs are skipped.

Usage
  git -C ../cascaderisk-data pull
  python c1_ingestion/load_live.py --data ../cascaderisk-data/Station_Rainfall_CSVs
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import psycopg

# ---------------------------------------------------------------- rules (same as reconcile.py)
FT_TO_M = 0.3048
FEET_STATIONS = {"Nagalagam Street"}          # used if the station layer file is not found
MAX_RAIN_MM_PER_HOUR = 250
DOUBLE_ENTRY_WINDOW = pd.Timedelta(minutes=10)
IMPOSSIBLE_HIGH_M, IMPOSSIBLE_LOW_M = 50.0, -10.0
SPIKE_WINDOW, SPIKE_DEV_M, SPIKE_MIN_POINTS = "12h", 1.5, 5
CONTEXT = pd.Timedelta(hours=12)              # saved readings read back for the spike check
SOURCE = "gauges_live"                        # as written in db/init/01_c1.sql
LOG_FILE = Path("data/db_load_log.csv")


def database_url():
    """DATABASE_URL from the environment, or from a .env file in the project root."""
    url = os.getenv("DATABASE_URL")
    env = Path(__file__).resolve().parents[1] / ".env"
    if not url and env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("DATABASE_URL="):
                url = line.split("=", 1)[1].strip()
    if not url:
        sys.exit("DATABASE_URL not set. Copy .env.example to .env first.")
    return url


def clean_name(s):
    return " ".join(str(s).split())


def feet_stations(path):
    """Stations measured in feet, from the station layer (as reconcile.py does)."""
    if path and Path(path).exists():
        feats = json.load(open(path, encoding="utf-8"))["features"]
        return {clean_name(f["properties"].get("gauge") or f["properties"].get("name"))
                for f in feats if str(f["properties"].get("Unit") or "m").strip().lower() == "ft"}
    print(f"NOTE: {path} not found, using FEET_STATIONS = {sorted(FEET_STATIONS)}")
    return FEET_STATIONS


def none_if_nan(v):
    return None if pd.isna(v) else v


# ---------------------------------------------------------------- read the collector CSVs
def read_csvs(folder, feet):
    files = sorted(Path(folder).glob("*.csv"))
    if not files:
        sys.exit(f"No CSV files in {folder}. Did you run: git -C ../cascaderisk-data pull ?")
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    df = df.drop_duplicates("objectid", keep="first")

    df["station"] = df["gauge"].map(clean_name)
    df["obs_time"] = pd.to_datetime(df["Observation_Time"], format="mixed")   # already Sri Lanka time
    k = df["station"].map(lambda s: FT_TO_M if s in feet else 1.0)
    df["water_level_m"] = (pd.to_numeric(df["water_level"], errors="coerce") * k).round(3)
    for src, dst in [("alertpull", "alert_m"), ("minorpull", "minor_m"), ("majorpull", "major_m")]:
        df[dst] = (pd.to_numeric(df[src], errors="coerce") * k).round(3)
    rain = pd.to_numeric(df["rain_fall"], errors="coerce")
    df["rainfall_mm"] = rain.where(rain <= MAX_RAIN_MM_PER_HOUR)
    df["bad_rain"] = rain > MAX_RAIN_MM_PER_HOUR

    df = df.sort_values(["station", "obs_time", "objectid"]).reset_index(drop=True)
    gap_to_next = df.groupby("station")["obs_time"].shift(-1) - df["obs_time"]
    df = df[~(gap_to_next < DOUBLE_ENTRY_WINDOW)]                # keep the later entry
    # several entries in the same second would break the primary key: keep the last
    return df.drop_duplicates(["station", "obs_time"], keep="last").reset_index(drop=True)


# ---------------------------------------------------------------- cleaning
def fill_thresholds(new, saved):
    cols = ["alert_m", "minor_m", "major_m"]
    new = new.sort_values(["station", "obs_time"])
    new[cols] = new.groupby("station")[cols].ffill()
    for c in cols:
        new[c] = new[c].fillna(new["station"].map(saved[c]))
    wrong = (new["alert_m"] > new["minor_m"]) | (new["minor_m"] > new["major_m"])
    for c in cols:
        new.loc[wrong, c] = new.loc[wrong, "station"].map(saved[c])
    return new, int(wrong.sum())


def quality_flags(new, context):
    """context = saved readings of the last 12 h, so the spike check has neighbours."""
    both = pd.concat([context.assign(is_new=False), new.assign(is_new=True)], ignore_index=True)
    both["obs_time"] = pd.to_datetime(both["obs_time"])
    both["water_level_m"] = pd.to_numeric(both["water_level_m"], errors="coerce")
    both = both.sort_values(["station", "obs_time"]).reset_index(drop=True)

    w = both["water_level_m"]
    impossible = (w > IMPOSSIBLE_HIGH_M) | (w < IMPOSSIBLE_LOW_M)
    both.loc[impossible, "water_level_m"] = None

    def spikes(d):
        s = d.set_index("obs_time")["water_level_m"]
        med = s.rolling(SPIKE_WINDOW, center=True, min_periods=SPIKE_MIN_POINTS).median()
        n = s.rolling(SPIKE_WINDOW, center=True, min_periods=1).count()
        return pd.Series((((s - med).abs() > SPIKE_DEV_M) & (n >= SPIKE_MIN_POINTS)).to_numpy(), index=d.index)

    suspect = both.groupby("station", group_keys=False)[["obs_time", "water_level_m"]].apply(spikes)
    both["quality_flag"] = None
    both.loc[suspect.reindex(both.index, fill_value=False), "quality_flag"] = "suspect"
    both.loc[impossible, "quality_flag"] = "impossible"
    return both[both["is_new"]].drop(columns="is_new")


def flood_status(r):
    lvl = r["water_level_m"]
    if pd.isna(lvl) or pd.isna(r["alert_m"]):
        return None
    if pd.notna(r["major_m"]) and lvl >= r["major_m"]:
        return "major"
    if pd.notna(r["minor_m"]) and lvl >= r["minor_m"]:
        return "minor"
    return "alert" if lvl >= r["alert_m"] else "normal"


# ---------------------------------------------------------------- database
def insert(cur, rows):
    cur.execute("""
        CREATE TEMP TABLE obs_in (
            station_id INTEGER, obs_time TIMESTAMP, water_level_m REAL, rainfall_mm REAL,
            flood_status TEXT, quality_flag TEXT, alert_m REAL, minor_m REAL, major_m REAL,
            source TEXT) ON COMMIT DROP
    """)
    cols = ["station_id", "obs_time", "water_level_m", "rainfall_mm", "flood_status",
            "quality_flag", "alert_m", "minor_m", "major_m", "source"]
    with cur.copy("COPY obs_in FROM STDIN") as copy:
        for row in rows[cols].itertuples(index=False):
            copy.write_row([none_if_nan(v) for v in row])
    cur.execute("""
        INSERT INTO gauge_obs (station_id, obs_time, water_level_m, rainfall_mm, flood_status,
                               quality_flag, alert_m, minor_m, major_m, source)
        SELECT station_id, obs_time, water_level_m, rainfall_mm, flood_status,
               quality_flag, alert_m, minor_m, major_m, source
        FROM obs_in
        ON CONFLICT (station_id, obs_time) DO NOTHING
    """)
    return cur.rowcount


def write_log(added, newest, errors):
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    first = not LOG_FILE.exists()
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        if first:
            f.write("run_time,rows_added,newest_obs_time,errors\n")
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S},{added},{newest or ''},\"{errors}\"\n")


def main():
    ap = argparse.ArgumentParser(description="Load live collector readings into gauge_obs")
    ap.add_argument("--data", default="../cascaderisk-data/Station_Rainfall_CSVs",
                    help="folder with the collector's station CSVs (data branch)")
    ap.add_argument("--stations-geojson", default="data/raw/stations/hydrostations.geojson",
                    help="station layer, to find stations measured in feet")
    args = ap.parse_args()

    errors = []
    added, newest = 0, None
    try:
        df = read_csvs(args.data, feet_stations(args.stations_geojson))

        with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
            cur.execute("SELECT name, station_id, alert_m, minor_m, major_m FROM stations")
            saved = pd.DataFrame(cur.fetchall(), columns=["name", "station_id", "alert_m", "minor_m", "major_m"])
            saved["name"] = saved["name"].map(clean_name)
            saved = saved.set_index("name")

            unknown = sorted(set(df["station"]) - set(saved.index))
            if unknown:
                msg = f"{len(unknown)} station(s) not in stations table, skipped: {unknown}"
                print("WARNING:", msg)
                errors.append(msg)
            df = df[df["station"].isin(saved.index)].copy()
            df["station_id"] = df["station"].map(saved["station_id"])

            cur.execute("SELECT station_id, MAX(obs_time) FROM gauge_obs GROUP BY station_id")
            last = dict(cur.fetchall())
            df["last_saved"] = pd.to_datetime(df["station_id"].map(last))
            new = df[df["last_saved"].isna() | (df["obs_time"] > df["last_saved"])].copy()

            if new.empty:
                print("No new readings. gauge_obs is up to date.")
            else:
                cur.execute("""
                    SELECT s.name, g.station_id, g.obs_time, g.water_level_m
                    FROM gauge_obs g JOIN stations s USING (station_id)
                    WHERE g.obs_time >= %s
                """, (new["obs_time"].min() - CONTEXT,))
                context = pd.DataFrame(cur.fetchall(),
                                       columns=["station", "station_id", "obs_time", "water_level_m"])
                context["station"] = context["station"].map(clean_name)
                context = context[context["station"].isin(new["station"])]
                context["water_level_m"] = context["water_level_m"].astype(float)

                new, fixed = fill_thresholds(new, saved)
                new = quality_flags(new, context)
                new["flood_status"] = new.apply(flood_status, axis=1)
                new["source"] = SOURCE

                added = insert(cur, new)
                newest = new["obs_time"].max()

                per = new.groupby("station").agg(rows=("obs_time", "size"), newest=("obs_time", "max"),
                                                 suspect=("quality_flag", lambda s: (s == "suspect").sum()),
                                                 impossible=("quality_flag", lambda s: (s == "impossible").sum()))
                print(per.to_string())
                print(f"\nrainfall over {MAX_RAIN_MM_PER_HOUR} mm/h set to empty: {int(new['bad_rain'].sum())}")
                print(f"thresholds out of order, replaced by saved ones: {fixed}")
                print(f"status: {new['flood_status'].value_counts(dropna=False).to_dict()}")

            cur.execute("SELECT count(*), max(obs_time) FROM gauge_obs WHERE source = %s", (SOURCE,))
            total, latest = cur.fetchone()

        print(f"\nadded {added} new readings (newest {newest})")
        print(f"gauge_obs now holds {total} live readings, latest {latest}")
    except Exception as err:
        errors.append(str(err).replace('"', "'"))
        write_log(added, newest, "; ".join(errors))
        raise
    write_log(added, newest, "; ".join(errors))


if __name__ == "__main__":
    main()