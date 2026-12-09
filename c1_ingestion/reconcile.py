"""
C1 - Reconcile: merge every water-level source into one clean hourly history per station.

Sources (highest priority first, when two sources hold the same reading):
  1. data/raw/gauges_live/      our GitHub Actions collector (data branch), Nov 2026 onwards
  2. data/raw/gauges_history/   hhumal/Irrigation-Dept-Manual-River-Gauge-Readings, Feb 2026 onwards
                                (no licence - credit the repository in the report)
  3. data/interim/dmc/dmc_levels.csv   DMC bulletins parsed by parsers/dmc_bulletins.py, Jun 2025 onwards
  + data/raw/stations/hydrostations.geojson   station coordinates, basin, unit (ft or m)

Output (data/clean/):
  gauge_history.csv    one row per station per reading, in metres, with flood status and source
  gap_report.csv       one row per station: coverage, gaps, quality notes, verdict
  reconcile_log.txt    what was merged, dropped and fixed

Rules
  - Gauge readings are deduplicated on objectid (the source's unique id); the live collector wins.
  - A DMC reading is dropped when a gauge reading exists for that station within 30 minutes
    (DMC prints the same gauges, so it is the same reading).
  - Flood thresholds come from each reading (alertpull / minorpull / majorpull, or the DMC table),
    because the station layer's thresholds are rounded or out of date. Station layer = last resort.
  - Feet stations (Unit = ft, e.g. Nagalagam Street) are converted to metres. DMC is already in metres.
  - Double entries: two gauge readings of one station less than 10 minutes apart are the same reading
    entered twice (or corrected); only the later one is kept.
  - Thresholds printed out of order (e.g. major 0.42 m below alert 5.0 m in a DMC bulletin) are replaced
    by the station's most common thresholds.
  - Rainfall above 250 mm in one hour is an entry error and is set to empty.
  - Quality flag per reading:
      impossible  level above 50 m or below -10 m (typing error, e.g. 111.3 for 11.13) -> level set to empty
      suspect     more than 1.5 m away from the median of the station's readings within +-6 h
                  (needs 5+ readings in that window). Value is KEPT: C2 decides whether to use it.
    Real floods rise and fall over many hours, so they are not flagged.

Usage:
    python c1_ingestion/reconcile.py --data data
"""
import argparse
import glob
import json
import os

import pandas as pd

FT_TO_M = 0.3048
DMC_MATCH_WINDOW = pd.Timedelta(minutes=30)
MAX_RAIN_MM_PER_HOUR = 250
GAP_HOURS = 2.0
DOUBLE_ENTRY_WINDOW = pd.Timedelta(minutes=10)
FLAT_HOURS = 72        # level unchanged this long (hourly sources) is reported as a possibly stuck gauge
IMPOSSIBLE_HIGH_M, IMPOSSIBLE_LOW_M = 50.0, -10.0
SPIKE_WINDOW, SPIKE_DEV_M, SPIKE_MIN_POINTS = "12h", 1.5, 5
THRESHOLDS = ["alert_level_m", "minor_flood_level_m", "major_flood_level_m"]


# ------------------------------------------------------------------ loading
def load_stations(path):
    feats = json.load(open(path, encoding="utf-8"))["features"]
    rows = []
    for f in feats:
        p = f["properties"]
        unit = str(p.get("Unit") or "m").strip().lower()
        k = FT_TO_M if unit == "ft" else 1.0
        rows.append({
            "station": " ".join(str(p["station"]).split()),
            "basin": " ".join(str(p["basin"]).split()),
            "latitude": p["latitude"], "longitude": p["longitude"], "unit": unit,
            "alert_level_m_layer": None if p.get("Alert_Level") is None else round(p["Alert_Level"] * k, 3),
            "minor_flood_level_m_layer": None if p.get("Minor_Flood_Level") is None else round(p["Minor_Flood_Level"] * k, 3),
            "major_flood_level_m_layer": None if p.get("Major_Flood_Level") is None else round(p["Major_Flood_Level"] * k, 3),
        })
    return pd.DataFrame(rows).set_index("station")


def load_gauge_folder(folder, source):
    files = glob.glob(os.path.join(folder, "*.csv"))
    if not files:
        return pd.DataFrame()
    df = pd.concat((pd.read_csv(f) for f in files), ignore_index=True)
    df["source"] = source
    return df


def prepare_gauges(live, history, stations, log):
    df = pd.concat([live, history], ignore_index=True)       # live first, so it wins
    before = len(df)
    df = df.drop_duplicates("objectid", keep="first")
    log.append(f"gauge readings: {before} loaded, {before - len(df)} duplicates removed (same objectid)")

    df["station"] = df["gauge"].map(lambda s: " ".join(str(s).split()))
    df["observation_time"] = pd.to_datetime(df["Observation_Time"], format="mixed")
    k = df["station"].map(stations["unit"]).map({"ft": FT_TO_M}).fillna(1.0)
    df["water_level_m"] = (df["water_level"] * k).round(3)
    for src, dst in [("alertpull", "alert_level_m"), ("minorpull", "minor_flood_level_m"),
                     ("majorpull", "major_flood_level_m")]:
        df[dst] = (df[src] * k).round(3)

    bad_rain = df["rain_fall"] > MAX_RAIN_MM_PER_HOUR
    log.append(f"rainfall: {int(bad_rain.sum())} impossible values (> {MAX_RAIN_MM_PER_HOUR} mm/h) set to empty")
    df["rainfall_mm"] = df["rain_fall"].where(~bad_rain)
    df = df[["station", "observation_time", "water_level_m", "rainfall_mm", *THRESHOLDS, "source", "objectid"]]

    df = df.sort_values(["station", "observation_time", "objectid"]).reset_index(drop=True)
    gap_to_next = df.groupby("station")["observation_time"].shift(-1) - df["observation_time"]
    double = gap_to_next < DOUBLE_ENTRY_WINDOW            # a later entry follows within 10 minutes
    log.append(f"double entries: {int(double.sum())} readings had a second entry within 10 minutes; "
               f"the later entry was kept")
    return df[~double].reset_index(drop=True)


def prepare_dmc(path, gauges, log):
    if not os.path.exists(path):
        log.append(f"DMC: {path} not found - skipped (run parsers/dmc_bulletins.py first)")
        return pd.DataFrame()
    d = pd.read_csv(path, parse_dates=["observation_time"])
    d = d.rename(columns={"rainfall_mm": "dmc_rainfall_mm", "rainfall_hours": "dmc_rainfall_hours"})
    keep = []
    for st, part in d.groupby("station"):
        g = gauges.loc[gauges["station"] == st, ["observation_time"]].sort_values("observation_time")
        part = part.sort_values("observation_time")
        if g.empty:
            keep.append(part)
            continue
        m = pd.merge_asof(part, g.rename(columns={"observation_time": "g_time"}),
                          left_on="observation_time", right_on="g_time",
                          direction="nearest", tolerance=DMC_MATCH_WINDOW)
        keep.append(part[m["g_time"].isna().to_numpy()])
    out = pd.concat(keep, ignore_index=True)
    log.append(f"DMC: {len(d)} readings, {len(d) - len(out)} already in gauge data (within 30 min) and dropped, "
               f"{len(out)} kept")
    return out[["station", "observation_time", "water_level_m", *THRESHOLDS,
                "dmc_rainfall_mm", "dmc_rainfall_hours", "source"]]


# ------------------------------------------------------------------ merging
def fill_thresholds(df, stations, log):
    """Readings without thresholds take the nearest earlier (else later) value of the same station."""
    missing_before = int(df["alert_level_m"].isna().sum())
    df = df.sort_values(["station", "observation_time"])
    df[THRESHOLDS] = df.groupby("station")[THRESHOLDS].transform(lambda s: s.ffill().bfill())
    for col in THRESHOLDS:                                   # last resort: station layer
        df[col] = df[col].fillna(df["station"].map(stations[col + "_layer"]))

    wrong = (df["alert_level_m"] > df["minor_flood_level_m"]) | (df["minor_flood_level_m"] > df["major_flood_level_m"])
    if wrong.any():
        usual = df[~wrong].groupby("station")[THRESHOLDS].agg(lambda s: s.mode().iloc[0] if s.notna().any() else None)
        for col in THRESHOLDS:
            df.loc[wrong, col] = df.loc[wrong, "station"].map(usual[col])
        log.append(f"thresholds: {int(wrong.sum())} readings had thresholds out of order "
                   f"({', '.join(sorted(df.loc[wrong, 'station'].unique()))}); replaced by the station's usual values")
    log.append(f"thresholds: {missing_before} readings had none; filled from the same station's "
               f"neighbouring readings, then the station layer. Still missing: {int(df['alert_level_m'].isna().sum())}")
    return df


def quality_flags(df, log):
    df = df.sort_values(["station", "observation_time"]).reset_index(drop=True)
    w = df["water_level_m"]
    impossible = (w > IMPOSSIBLE_HIGH_M) | (w < IMPOSSIBLE_LOW_M)
    df["water_level_original_m"] = w.where(impossible)       # keep what was printed, for the record
    df.loc[impossible, "water_level_m"] = None

    def spikes(d):
        s = d.set_index("observation_time")["water_level_m"]
        med = s.rolling(SPIKE_WINDOW, center=True, min_periods=SPIKE_MIN_POINTS).median()
        n = s.rolling(SPIKE_WINDOW, center=True, min_periods=1).count()
        return pd.Series((((s - med).abs() > SPIKE_DEV_M) & (n >= SPIKE_MIN_POINTS)).to_numpy(), index=d.index)

    suspect = df.groupby("station", group_keys=False)[["observation_time", "water_level_m"]].apply(spikes)
    df["quality_flag"] = None
    df.loc[suspect.reindex(df.index, fill_value=False), "quality_flag"] = "suspect"
    df.loc[impossible, "quality_flag"] = "impossible"
    log.append(f"quality: {int(impossible.sum())} impossible levels set to empty, "
               f"{int((df['quality_flag'] == 'suspect').sum())} readings flagged suspect (kept)")
    return df


def flood_status(df):
    w = df["water_level_m"]
    status = pd.Series("normal", index=df.index)
    status[w >= df["alert_level_m"]] = "alert"
    status[w >= df["minor_flood_level_m"]] = "minor"
    status[w >= df["major_flood_level_m"]] = "major"
    status[df["alert_level_m"].isna() | w.isna() | df["quality_flag"].notna()] = None
    return status


def gap_report(df):
    rows = []
    for st, d in df.groupby("station"):
        t = d["observation_time"]
        hourly = d[d["source"] != "dmc_bulletin"]
        h_start = hourly["observation_time"].min() if len(hourly) else t.max()
        th = t[t >= h_start]                                   # hourly period, all sources (DMC fills gaps)
        diff_h = th.diff().dt.total_seconds() / 3600
        gaps = diff_h[diff_h > GAP_HOURS]
        if len(hourly) > 1:
            span = (hourly["observation_time"].max() - h_start).total_seconds() / 3600
            hourly_cov = round(100 * min(1, len(hourly) / (span + 1)), 1)
        else:
            hourly_cov = 0.0
        early = d[t < h_start]
        hv = hourly.dropna(subset=["water_level_m"])
        run_id = (hv["water_level_m"] != hv["water_level_m"].shift()).cumsum()
        runs = hv.groupby(run_id)["observation_time"].agg(["min", "max", "size"])
        runs["h"] = (runs["max"] - runs["min"]).dt.total_seconds() / 3600
        flat = runs.loc[runs["h"].idxmax()] if len(runs) else None
        flat_h = round(float(flat["h"]), 1) if flat is not None else 0.0
        zero_pct = round(100 * (d["water_level_m"] == 0).mean(), 1)
        neg_pct = round(100 * (d["water_level_m"] < 0).mean(), 1)
        night = int(((diff_h >= 11) & (diff_h <= 14)).sum())
        has_thr = bool(d[THRESHOLDS].notna().all(axis=None))

        notes = []
        if len(d) < 100 or zero_pct > 90:
            verdict = "exclude: no usable data"
        else:
            if night > 100:
                notes.append("daytime readings only")
            elif hourly_cov < 90:
                notes.append("many gaps in hourly period")
            if not has_thr:
                notes.append("missing flood thresholds")
            if neg_pct > 50:
                notes.append("gauge zero below datum (normalise per station)")
            if flat_h >= FLAT_HOURS:
                notes.append(f"level unchanged for {flat_h / 24:.0f} days from {flat['min']:%Y-%m-%d} (gauge may be stuck)")
            verdict = ("use with care: " + "; ".join(notes)) if notes else "good"

        rows.append({
            "station": st, "basin": d["basin"].iloc[0],
            "first_reading": t.min(), "last_reading": t.max(), "readings": len(d),
            "from_live": int((d["source"] == "gauges_live").sum()),
            "from_history": int((d["source"] == "gauges_history").sum()),
            "from_dmc": int((d["source"] == "dmc_bulletin").sum()),
            "dmc_only_period": f"{early['observation_time'].min():%Y-%m-%d} to {h_start:%Y-%m-%d}" if len(early) else "",
            "dmc_only_readings": len(early),
            "hourly_period_start": h_start,
            "hourly_period_coverage_pct": hourly_cov,
            "gaps_over_2h": len(gaps), "gaps_over_24h": int((gaps > 24).sum()),
            "longest_gap_h": round(float(gaps.max()), 1) if len(gaps) else 0.0,
            "longest_gap_ends": th[gaps.idxmax()] if len(gaps) else None,
            "max_level_m": d.loc[d["quality_flag"].isna(), "water_level_m"].max(),
            "readings_minor_or_major": int(d["flood_status"].isin(["minor", "major"]).sum()),
            "suspect_readings": int((d["quality_flag"] == "suspect").sum()),
            "impossible_readings": int((d["quality_flag"] == "impossible").sum()),
            "longest_unchanged_h": flat_h,
            "longest_unchanged_from": flat["min"] if flat is not None else None,
            "zero_readings_pct": zero_pct, "negative_readings_pct": neg_pct,
            "has_all_thresholds": has_thr, "verdict": verdict,
        })
    return pd.DataFrame(rows).sort_values(["verdict", "station"])


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data", help="the project data folder")
    a = ap.parse_args()
    raw, clean = os.path.join(a.data, "raw"), os.path.join(a.data, "clean")
    os.makedirs(clean, exist_ok=True)
    log = []

    stations = load_stations(os.path.join(raw, "stations", "hydrostations.geojson"))
    live = load_gauge_folder(os.path.join(raw, "gauges_live"), "gauges_live")
    history = load_gauge_folder(os.path.join(raw, "gauges_history"), "gauges_history")
    log.append(f"files: {len(live)} live rows, {len(history)} history rows, {len(stations)} stations")
    if live.empty and history.empty:
        raise SystemExit(f"No gauge CSVs found in {raw}\\gauges_live or {raw}\\gauges_history")

    gauges = prepare_gauges(live, history, stations, log)
    dmc = prepare_dmc(os.path.join(a.data, "interim", "dmc", "dmc_levels.csv"), gauges, log)

    df = pd.concat([gauges, dmc], ignore_index=True)
    df = fill_thresholds(df, stations, log)
    df["basin"] = df["station"].map(stations["basin"])
    df["latitude"] = df["station"].map(stations["latitude"])
    df["longitude"] = df["station"].map(stations["longitude"])
    df = quality_flags(df, log)
    df["flood_status"] = flood_status(df)

    unknown = sorted(set(df["station"]) - set(stations.index))
    if unknown:
        log.append(f"WARNING: stations not in the station layer: {unknown}")

    cols = ["station", "basin", "latitude", "longitude", "observation_time", "water_level_m", "flood_status",
            "quality_flag", "water_level_original_m",
            *THRESHOLDS, "rainfall_mm", "dmc_rainfall_mm", "dmc_rainfall_hours", "source", "objectid"]
    df = df[cols].sort_values(["station", "observation_time"]).reset_index(drop=True)
    df.to_csv(os.path.join(clean, "gauge_history.csv"), index=False)

    rep = gap_report(df)
    rep.to_csv(os.path.join(clean, "gap_report.csv"), index=False)

    log.append(f"result: {len(df)} readings, {df['station'].nunique()} stations, "
               f"{df['observation_time'].min()} to {df['observation_time'].max()}")
    log.append("verdicts: " + ", ".join(f"{v} {k}" for k, v in rep["verdict"].str.split(":").str[0].value_counts().items()))
    with open(os.path.join(clean, "reconcile_log.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(log) + "\n")
    print("\n".join(log))


if __name__ == "__main__":
    main()
