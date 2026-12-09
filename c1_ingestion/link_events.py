"""
C1 - Link DMC flood events to gauge readings: the ground-truth table for C2.

Input : data/interim/sitreps/flood_events.csv       (parsers/dmc_situation_reports.py)
        data/interim/sitreps/station_districts.csv
        data/clean/gauge_history.csv                (reconcile.py)
Output: data/clean/flood_events.csv            one row per DMC flood event, with what its gauges showed
        data/clean/flood_event_stations.csv    one row per event per station in that district

For each event the gauge window is: event start - 1 day  to  last DMC report + 1 day.
Only readings without a quality_flag are used.

gauge_confirmed:
  yes        a station in the district reached minor or major flood level in the window
  alert only a station reached alert level, not flood level
  no         stations had readings in the window but stayed normal
             (the flood may have been on a river without a gauge, or was flash / urban flooding)
  no data    no station in the district had readings in the window

Usage:
    python c1_ingestion/link_events.py --data data
"""
import argparse
import os

import pandas as pd

RANK = {"normal": 0, "alert": 1, "minor": 2, "major": 3}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    a = ap.parse_args()
    inter = os.path.join(a.data, "interim", "sitreps")
    clean = os.path.join(a.data, "clean")

    ev = pd.read_csv(os.path.join(inter, "flood_events.csv"), parse_dates=["event_start", "last_report"])
    sd = pd.read_csv(os.path.join(inter, "station_districts.csv"))
    g = pd.read_csv(os.path.join(clean, "gauge_history.csv"), parse_dates=["observation_time"],
                    usecols=["station", "observation_time", "water_level_m", "flood_status", "quality_flag",
                             "major_flood_level_m"],
                    low_memory=False)   # read in one go: avoids a pandas error on mixed column types
    g = g[g["quality_flag"].isna() & g["flood_status"].notna()]
    first_data = g["observation_time"].min()

    per_station, per_event = [], []
    for _, e in ev.iterrows():
        lo, hi = e["event_start"] - pd.Timedelta(days=1), e["last_report"] + pd.Timedelta(days=2)
        stations = sd.loc[sd["district"] == e["district"], "station"].tolist()
        best = None
        for st in stations:
            w = g[(g["station"] == st) & g["observation_time"].between(lo, hi)]
            if w.empty:
                continue
            peak = w.loc[w["water_level_m"].idxmax()]
            worst = max(w["flood_status"], key=RANK.get)
            row = {"event_id": e["event_id"], "district": e["district"], "station": st, "readings": len(w),
                   "worst_status": worst, "peak_level_m": peak["water_level_m"],
                   "peak_time": peak["observation_time"], "major_flood_level_m": peak["major_flood_level_m"]}
            per_station.append(row)
            if best is None or (RANK[worst], row["peak_level_m"] / max(row["major_flood_level_m"], 0.01)) > \
                    (RANK[best["worst_status"]], best["peak_level_m"] / max(best["major_flood_level_m"], 0.01)):
                best = row

        if not stations:
            confirmed = "no gauge in district"
        elif best is None:
            confirmed = "no data" if hi >= first_data else "before gauge data"
        else:
            confirmed = {3: "yes", 2: "yes", 1: "alert only", 0: "no"}[RANK[best["worst_status"]]]
        per_event.append({
            **e.to_dict(), "gauge_window_start": lo.date(), "gauge_window_end": hi.date(),
            "stations_in_district": len(stations), "gauge_confirmed": confirmed,
            "worst_status": best["worst_status"] if best else None,
            "peak_station": best["station"] if best else None,
            "peak_level_m": best["peak_level_m"] if best else None,
            "peak_time": best["peak_time"] if best else None,
        })

    out = pd.DataFrame(per_event)
    out.to_csv(os.path.join(clean, "flood_events.csv"), index=False)
    pd.DataFrame(per_station).to_csv(os.path.join(clean, "flood_event_stations.csv"), index=False)
    print(f"{len(out)} flood events: " + ", ".join(f"{v} {k}" for k, v in out["gauge_confirmed"].value_counts().items()))


if __name__ == "__main__":
    main()
