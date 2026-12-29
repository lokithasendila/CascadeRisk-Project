"""Build the C2 training table: one row per station per UTC day.

Run from the project root:  python c2_prediction/build_features.py
"""
import os
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "clean" / "features" / "training_table.csv"


def database_url():
    url = os.getenv("DATABASE_URL")
    env = ROOT / ".env"
    if not url and env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "DATABASE_URL":
                url = value.strip().strip("\"'")
    if not url:
        raise SystemExit("DATABASE_URL not found in .env")
    # Remove a driver suffix such as postgresql+psycopg2://
    scheme, rest = url.split("://", 1)
    return scheme.split("+")[0] + "://" + rest


def query(conn, sql):
    with conn.cursor() as cur:
        cur.execute(sql)
        return pd.DataFrame(cur.fetchall(), columns=[c[0] for c in cur.description])


def load_tables():
    try:
        import psycopg as driver
    except ImportError:
        import psycopg2 as driver

    conn = driver.connect(database_url())
    try:
        stations = query(conn, """
            SELECT station_id, name, basin, alert_m, minor_m
            FROM stations WHERE usable""")
        gauge = query(conn, """
            SELECT g.station_id, g.obs_time, g.water_level_m,
                   COALESCE(g.alert_m, s.alert_m) AS alert_m,
                   COALESCE(g.minor_m, s.minor_m) AS minor_m
            FROM gauge_obs g JOIN stations s USING (station_id)
            WHERE s.usable
              AND g.water_level_m IS NOT NULL
              AND g.quality_flag IS DISTINCT FROM 'impossible'""")
        rain = query(conn, """
            SELECT area_id, day, imerg_mm
            FROM rain_daily WHERE area_type = 'station'""")
    finally:
        conn.close()
    return stations, gauge, rain


def build(stations, gauge, rain):
    # Gauge times are Sri Lanka time; IMERG days are UTC.
    gauge = gauge.copy()
    gauge["day"] = (pd.to_datetime(gauge["obs_time"])
                    - pd.Timedelta(hours=5, minutes=30)).dt.normalize()
    gauge = gauge.sort_values(["station_id", "obs_time"])
    daily = gauge.groupby(["station_id", "day"]).agg(
        level=("water_level_m", "last"),
        level_max=("water_level_m", "max"),
        alert_m=("alert_m", "last"),
        minor_m=("minor_m", "last"),
    )

    rain = rain.copy()
    rain["day"] = pd.to_datetime(rain["day"])
    rain["area_id"] = rain["area_id"].astype(str)
    wide = rain.pivot(index="day", columns="area_id", values="imerg_mm")
    wide = wide.asfreq("D").astype(float)

    ids = stations["station_id"].astype(str)
    missing = sorted(set(ids) - set(wide.columns))
    if len(missing) == len(ids):
        raise SystemExit("No rain matches any station_id. Check rain_daily.area_id.")
    if missing:
        print("Warning: no rain for station_id", missing)
    wide = wide.reindex(columns=ids)

    tables = []
    for s in stations.itertuples():
        sid = s.station_id
        if sid not in daily.index.get_level_values(0):
            continue
        g = daily.loc[sid]
        # A full calendar, so "3 days" and "next day" mean real days.
        g = g.reindex(pd.date_range(g.index.min(), g.index.max(), freq="D", name="day"))

        t = pd.DataFrame(index=g.index)
        t["station_id"] = sid
        t["level_m"] = g["level"]
        t["level_max_3d"] = g["level_max"].rolling(3, min_periods=1).max()
        t["to_alert_m"] = g["alert_m"] - g["level"]
        t["to_minor_m"] = g["minor_m"] - g["level"]
        t["rise_1d_m"] = g["level"] - g["level"].shift(1)

        # "Basin" rain = mean of the OTHER stations in the same basin.
        others = stations[(stations["basin"] == s.basin)
                          & (stations["station_id"] != sid)]["station_id"].astype(str)
        own = wide[str(sid)]
        basin = wide[list(others)].mean(axis=1) if len(others) else own
        for n in (1, 3, 7, 14):
            t[f"rain_{n}d"] = own.rolling(n, min_periods=n).sum().reindex(t.index)
            t[f"basin_rain_{n}d"] = basin.rolling(n, min_periods=n).sum().reindex(t.index)

        next_max = g["level_max"].shift(-1)
        next_minor = g["minor_m"].shift(-1).fillna(g["minor_m"])
        known = next_max.notna() & next_minor.notna()
        t["label"] = np.where(known, (next_max >= next_minor).astype(float), np.nan)

        # Keep only days that have a gauge reading.
        tables.append(t[t["level_m"].notna()])

    return pd.concat(tables).reset_index()


def main():
    table = build(*load_tables())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT, index=False)

    print("Saved:", OUT)
    print("Rows:", len(table), " Stations:", table["station_id"].nunique())
    print("Dates:", table["day"].min().date(), "to", table["day"].max().date())
    print("Flood (1):", int((table["label"] == 1).sum()),
          " No flood (0):", int((table["label"] == 0).sum()),
          " Unknown:", int(table["label"].isna().sum()))
    print("Rows with missing rain:", int(table["rain_14d"].isna().sum()))
    ditwah = table[table["day"].between("2025-11-24", "2025-11-30")]
    print("\nDitwah check:")
    print(ditwah.groupby("day").agg(rain_1d=("rain_1d", "mean"),
                                    floods_next_day=("label", "sum")).round(1))


if __name__ == "__main__":
    main()