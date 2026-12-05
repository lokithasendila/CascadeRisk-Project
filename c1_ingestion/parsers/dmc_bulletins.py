"""
C1 - FR04: parse DMC river water-level bulletins into station / time / level rows.

Input : data/raw/dmc_bulletins/  (branch data_lk_dmc_river_water_level_and_flood_warnings
        of github.com/nuuuwan/lk_dmc, MIT licence - cite arXiv:2510.04124)
Output: data/interim/dmc/
          dmc_bulletin_rows.csv   one row per station per bulletin, as printed
          dmc_levels.csv          one row per station per reading time (deduplicated, metres)
          dmc_warnings.csv        flood warning / withdrawal notices (no table to parse)
          dmc_parse_report.csv    one row per document: parsed or why not

Each bulletin table row looks like this once the PDF is turned into text:
    Kelani GangaHanwellam7.008.0010.002.422.40Normal9.6
    basin/tributary | station | unit | alert | minor | major | level t-1h | level t | status | trend | rainfall
The two level columns are named in the header, e.g. "Water Level at 8:00 am" and "Water Level at 9:00 am".

Usage:
    python c1_ingestion/parsers/dmc_bulletins.py --raw data/raw/dmc_bulletins --out data/interim/dmc
"""
import argparse
import glob
import json
import os
import re
from datetime import datetime, timedelta

import pandas as pd

FT_TO_M = 0.3048

# Station names as they appear in the gauge CSVs. Bulletin spellings that differ map here.
STATIONS = [
    "Nagalagam Street", "Hanwella", "Glencourse", "Kithulgala", "Holombuwa", "Deraniyagala",
    "Norwood", "Putupaula", "Ellagawa", "Rathnapura", "Magura", "Kalawellawa (Millakanda)",
    "Baddegama", "Thawalama", "Thalgahagoda", "Panadugama", "Pitabeddara", "Urawa",
    "Moraketiya", "Thanamalwila", "Wellawaya", "Kuda Oya", "Katharagama", "Nakkala",
    "Siyambalanduwa", "Padiyathalawa", "Manampitiya", "Weraganthota", "Peradeniya",
    "Nawalapitiya", "Thaldena", "Horowpothana", "Yaka Wewa", "Thanthirimale", "Galgamuwa",
    "Moragaswewa", "Badalgama", "Giriulla", "Dunamale", "Thambuththegama", "Ampara",
]
ALIASES = {
    "Kalawellawa(Millakanda)": "Kalawellawa (Millakanda)",
    "Manampitiya (HMIS)": "Manampitiya",
}

NUM2 = r"-?\d+\.\d{2}"
NAME_RE = "|".join(re.escape(n) for n in sorted(STATIONS + list(ALIASES), key=len, reverse=True))
ROW_RE = re.compile(
    rf"(?P<station>{NAME_RE})\s*(?P<unit>ft|m)\s*"
    rf"(?P<alert>{NUM2})\s*(?P<minor>{NUM2})\s*(?P<major>{NUM2})\s*"
    rf"(?P<level_prev>{NUM2}|NA|-)\s*(?P<level>{NUM2}|NA|-)\s*"
    r"(?P<status>Normal|Alert|Minor Flood|Major Flood|NA)?\s*"
    r"(?P<trend>Rising|Falling)?\s*"
    r"(?P<rain>\d+(?:\.\d+)?|NA|-)?\s*$"
)
DATE_RE = re.compile(r"DATE\s*:\s*(\d{1,2}-[A-Za-z]{3}-\d{4})\s*TIME\s*:\s*(\d{1,2}[:.]\d{2}\s*[AaPp][Mm])")
LEVEL_AT_RE = re.compile(r"Water Level at\s*(\d{1,2}[:.]\d{2}\s*[AaPp][Mm])")
RAIN_RE = re.compile(r"(\d{1,2})\s*Hr\s*RF", re.I)


def to_float(s):
    return None if s in (None, "", "NA", "-") else float(s)


def parse_clock(s):
    s = re.sub(r"\s+", "", s.replace(".", ":")).upper()
    try:
        return datetime.strptime(s, "%I:%M%p").time()
    except ValueError:                      # e.g. "00:30 AM" or "13:00 PM"
        return datetime.strptime(s[:-2], "%H:%M").time()


def place(day, clock, not_after):
    """Put a clock time on the issue date; if that lands after the issue time, it was the day before."""
    t = datetime.combine(day, clock)
    return t - timedelta(days=1) if t > not_after + timedelta(minutes=30) else t


def parse_doc(folder):
    meta = json.load(open(os.path.join(folder, "doc.json"), encoding="utf-8"))
    txt_path = os.path.join(folder, "doc.txt")
    text = open(txt_path, encoding="utf-8").read() if os.path.exists(txt_path) else ""
    report = {"doc_id": meta["doc_id"], "description": meta.get("description", "").strip(),
              "date_str": meta.get("date_str"), "time_str": meta.get("time_str"), "rows": 0}

    # issue time: printed DATE/TIME, else the index's date and time
    m = DATE_RE.search(text)
    if m:
        issued = datetime.combine(datetime.strptime(m[1], "%d-%b-%Y").date(), parse_clock(m[2]))
        report["time_source"] = "printed"
    else:
        issued = datetime.strptime(f"{meta['date_str']} {meta.get('time_str') or '00:00'}", "%Y-%m-%d %H:%M")
        report["time_source"] = "index"

    # reading times from the column headers
    clocks = [parse_clock(c) for c in LEVEL_AT_RE.findall(text)[:2]]
    if len(clocks) == 2:
        t_prev, t_now = (place(issued.date(), c, issued) for c in clocks)
        if t_prev >= t_now:
            t_prev = t_now - timedelta(hours=1)
        report["reading_time_source"] = "header"
    else:
        t_now = issued.replace(minute=0, second=0)
        t_prev = t_now - timedelta(hours=1)
        report["reading_time_source"] = "assumed (issue hour)"

    rain_h = RAIN_RE.search(text)
    rows = []
    for line in text.split("\n"):
        r = ROW_RE.search(line.strip())
        if not r:
            continue
        unit = r["unit"]
        k = FT_TO_M if unit == "ft" else 1.0
        conv = lambda v: None if v is None else round(v * k, 3)
        rows.append({
            "doc_id": meta["doc_id"], "issued_at": issued,
            "station": ALIASES.get(r["station"], r["station"]), "unit_printed": unit,
            "alert_level_m": conv(to_float(r["alert"])),
            "minor_flood_level_m": conv(to_float(r["minor"])),
            "major_flood_level_m": conv(to_float(r["major"])),
            "level_prev_time": t_prev, "level_prev_m": conv(to_float(r["level_prev"])),
            "level_time": t_now, "level_m": conv(to_float(r["level"])),
            "status": r["status"], "trend": r["trend"],
            "rainfall_mm": to_float(r["rain"]),
            "rainfall_hours": int(rain_h[1]) if rain_h else None,
        })

    report["rows"] = len(rows)
    if rows:
        report["result"] = "parsed" if len(rows) >= 30 else "partial table"
    elif len(text) < 300:
        report["result"] = "no text in PDF (scanned image)"
    elif re.search(r"warn|withdraw|advisory", report["description"], re.I):
        report["result"] = "warning notice (letter, no table)"
    else:
        report["result"] = "no table found"
    return rows, report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="data/raw/dmc_bulletins")
    ap.add_argument("--out", default="data/interim/dmc")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    raw = os.path.abspath(a.raw)
    folders = sorted(os.path.dirname(p) for p in glob.glob(os.path.join(raw, "**", "doc.json"), recursive=True))
    print(f"Looking in: {raw}")
    print(f"Found {len(folders)} bulletin folders (expected 1188)")
    if not folders:
        raise SystemExit(
            "No bulletins found. Unzip 4a_dmc_bulletins_text_json_raw.zip so that this path exists:\n"
            f"  {os.path.join(raw, 'data', 'lk_dmc_river_water_level_and_flood_warnings', '2020s')}")

    all_rows, reports = [], []
    for f in folders:
        try:
            rows, rep = parse_doc(f)
        except Exception as err:                    # one bad file must not stop the whole run
            rows, rep = [], {"doc_id": os.path.basename(f), "rows": 0, "result": f"error: {err}"}
        all_rows += rows
        reports.append(rep)

    if not all_rows:
        pd.DataFrame(reports).to_csv(os.path.join(a.out, "dmc_parse_report.csv"), index=False)
        raise SystemExit("Bulletins were found but no table rows were read. "
                         f"See {os.path.join(a.out, 'dmc_parse_report.csv')} and send it to the team.")

    rows = pd.DataFrame(all_rows).sort_values(["issued_at", "station"])
    rows.to_csv(os.path.join(a.out, "dmc_bulletin_rows.csv"), index=False)

    # long format: each printed row gives two readings (t-1h and t); keep one value per station per time
    prev = rows[["station", "level_prev_time", "level_prev_m", "doc_id"]].set_axis(
        ["station", "observation_time", "water_level_m", "doc_id"], axis=1)
    now = rows[["station", "level_time", "level_m", "doc_id", "status", "trend", "rainfall_mm", "rainfall_hours",
                "alert_level_m", "minor_flood_level_m", "major_flood_level_m"]].rename(
        columns={"level_time": "observation_time", "level_m": "water_level_m"})
    levels = pd.concat([now, prev], ignore_index=True).dropna(subset=["water_level_m"])
    levels = levels.drop_duplicates(["station", "observation_time"], keep="first")  # "now" columns win
    levels["source"] = "dmc_bulletin"
    levels = levels.sort_values(["station", "observation_time"])
    levels.to_csv(os.path.join(a.out, "dmc_levels.csv"), index=False)

    rep = pd.DataFrame(reports)
    rep.to_csv(os.path.join(a.out, "dmc_parse_report.csv"), index=False)
    rep[rep["result"].str.startswith("warning")][["doc_id", "date_str", "time_str", "description"]] \
        .to_csv(os.path.join(a.out, "dmc_warnings.csv"), index=False)

    print(f"{len(folders)} documents: " + ", ".join(f"{v} {k}" for k, v in rep["result"].value_counts().items()))
    print(f"{len(rows)} table rows -> {len(levels)} station readings, "
          f"{levels['observation_time'].min()} to {levels['observation_time'].max()}")


if __name__ == "__main__":
    main()