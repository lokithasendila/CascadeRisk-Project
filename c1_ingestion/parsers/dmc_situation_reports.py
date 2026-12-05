"""
C1 - Parse DMC situation reports into a list of district disaster records and flood events.

Input : data/raw/dmc_sitreps/  (branch data_lk_dmc_situation_reports of github.com/nuuuwan/lk_dmc,
        2025 and 2026 checked out; MIT licence - cite arXiv:2510.04124)
        data/raw/stations/hydrostations.geojson
        data/raw/boundaries/lka_adm2.geojson   (geoBoundaries Sri Lanka districts, CC BY 4.0)
Output: data/interim/sitreps/
          sitrep_district_records.csv   one row per report per district: hazards, flood yes/no, start date
          flood_events.csv              consecutive flood reports for one district joined into one event
          station_districts.csv         which district each gauge station is in
          ditwah_impact_by_district.csv Cyclone Ditwah totals per district (latest recovery report)
          sitrep_parse_report.csv       one row per report: how it was read

What is read: the district name and the disaster type (and start date when printed).
What is NOT read: affected people / deaths. In the PDF text those numbers are glued together
(e.g. "2026.11.01-1912550721222") and cannot be split reliably.

Usage:
    python c1_ingestion/parsers/dmc_situation_reports.py --data data
"""
import argparse
import glob
import json
import os
import re
from datetime import timedelta

import pandas as pd

# English names as printed, mapped to the geoBoundaries name
EN = {
    "Ampara": "Ampara", "Anuradhapura": "Anuradhapura", "Badulla": "Badulla", "Batticaloa": "Batticaloa",
    "Colombo": "Colombo", "Galle": "Galle", "Gampaha": "Gampaha", "Hambantota": "Hambantota",
    "Jaffna": "Jaffna", "Kalutara": "Kalutara", "Kandy": "Kandy", "Kegalle": "Kegalle", "Kegalla": "Kegalle",
    "Kilinochchi": "Kilinochchi", "Kurunegala": "Kurunegala", "Mannar": "Mannar", "Matale": "Matale",
    "Matara": "Matara", "Monaragala": "Monaragala", "Moneragala": "Monaragala", "Mullaitivu": "Mullaitivu",
    "Mullaitheevu": "Mullaitivu", "Mulathivu": "Mullaitivu", "Nuwara Eliya": "Nuwara Eliya",
    "Nuwaraeliya": "Nuwara Eliya", "Polonnaruwa": "Polonnaruwa", "Puttalam": "Puttalam",
    "Ratnapura": "Ratnapura", "Rathnapura": "Ratnapura", "Trincomalee": "Trincomalee", "Vavuniya": "Vavuniya",
}
# Sinhala names, including spellings broken by the PDF font (seen in the 2025 Ditwah reports)
SI = {
    "Ampara": ["අම්පාර", "අම්පොර"], "Anuradhapura": ["අනුරාධපුර", "අනුරොධපුර"],
    "Badulla": ["බදුල්ල"], "Batticaloa": ["මඩකලපුව", "මඩ ලපුව"],
    "Colombo": ["කොළඹ", "පකාළඹ", "ම ොළඹ", "මකොළඹ"], "Galle": ["ගාල්ල", "ගොල්ල"],
    "Gampaha": ["ගම්පහ"], "Hambantota": ["හම්බන්තොට", "හම්බන්තාට", "හම්බන්පතාට", "හම්බන්මතොට", "හම්බනමතොට"],
    "Jaffna": ["යාපනය", "යොපනය", "යොප ය"], "Kalutara": ["කළුතර", "ළුතර"],
    "Kandy": ["මහනුවර", "හනුවර"], "Kegalle": ["කෑගල්ල", "ෑගල්ල"],
    "Kilinochchi": ["කිලිනොච්චි", "කිලිපනාච්චි", "කිලිම ොච්චි"], "Kurunegala": ["කුරුණෑගල"],
    "Mannar": ["මන්නාරම", "මන් ොරම"], "Matale": ["මාතලේ", "මාතපල්", "මාත්ල්", "මොතමල්", "ොතමල්"],
    "Matara": ["මාතර", "මොතර", "ොතර"],
    "Monaragala": ["මොණරාගල", "පමාණරාගල", "ම ොණරොගල", "මමොණරොගල", "්මාණරාගල"],
    "Mullaitivu": ["මුලතිව්", "මුලතිව්න"], "Nuwara Eliya": ["නුවරඑළිය", "නුවරඑලිය"],
    "Polonnaruwa": ["පොළොන්නරුව", "පපාපලාන්නරුව", "මපොමලොන් රුව"], "Puttalam": ["පුත්තලම", "පුත්තල"],
    "Ratnapura": ["රත්නපුර", "රත් පුර"], "Trincomalee": ["ත්‍රිකුණාමලය", "ත්‍රිකුණොමලය", "ත්‍රිකුණො ලය"],
    "Vavuniya": ["වවුනියාව", "වවුනියොව", "වව්නියොව", "වව්නියාව"],
}
# "Nuwara" alone is part of Nuwara Eliya, so Kandy is only matched as

HAZARDS = {
    "flash flood": "Flash Flood", "falsh flood": "Flash Flood", "flood": "Flood", "heavy rain": "Heavy Rain", "high wind": "High Wind",
    "strong wind": "High Wind", "landslide": "Landslide", "land slide": "Landslide", "earth slip": "Landslide",
    "cutting failure": "Cutting Failure", "rock fall": "Rock Fall", "tree fall": "Tree Fall",
    "tree fallen": "Tree Fall", "lightning": "Lightning", "drought": "Drought", "dry weather": "Drought",
    "cyclone": "Cyclone", "tornado": "Tornado", "sea erosion": "Sea Erosion", "wild elephant": "Wild Elephant",
}
HAZ_RE = re.compile("|".join(sorted(map(re.escape, HAZARDS), key=len, reverse=True)), re.I)
EN_RE = re.compile(r"(?<![A-Za-z])(" + "|".join(sorted(map(re.escape, EN), key=len, reverse=True)) + r")(?![A-Za-z])")
SI_FLOOD = ("ගංවතුර", "ක්ෂණික ගංවතුර")
DATE_RE = re.compile(r"(20\d{2})[./-](\d{1,2})[./-](\d{1,2})")
WINDOW = 260          # characters after a district name that belong to its table row


def read_english(text):
    hits = list(EN_RE.finditer(text))
    rows = {}
    for i, m in enumerate(hits):
        end = min(hits[i + 1].start() if i + 1 < len(hits) else len(text), m.end() + WINDOW)
        window = text[m.end():end]
        haz = sorted({HAZARDS[h.lower()] for h in HAZ_RE.findall(window)})
        if not haz:
            continue                                   # a name in prose, not a table row
        d = DATE_RE.search(window)
        district = EN[m.group(1)]
        r = rows.setdefault(district, {"hazards": set(), "commenced": None})
        r["hazards"].update(haz)
        if d and not r["commenced"]:
            r["commenced"] = f"{d[1]}-{int(d[2]):02d}-{int(d[3]):02d}"
    return rows


def read_english_scrambled(text):
    """Some PDFs print the cells out of order, so a hazard is not next to its district.
    Then every district named in the table gets the hazards found anywhere in the table."""
    start = text.find("GRAND TOTAL")
    if start < 0:
        return {}
    table = text[start:]
    names = {EN[n] for n in EN_RE.findall(table)}
    haz = {HAZARDS[h.lower()] for h in HAZ_RE.findall(table)}
    if not names or not haz:
        return {}
    d = DATE_RE.search(table)
    commenced = f"{d[1]}-{int(d[2]):02d}-{int(d[3]):02d}" if d else None
    return {n: {"hazards": set(haz), "commenced": commenced} for n in names}


def read_sinhala(text):
    """Sinhala-only district table: '<row no> <district> <DS count> ...'. Hazards are printed once for all rows."""
    rows = {}
    flood = any(w in text for w in SI_FLOOD)
    for line in text.split("\n"):
        m = re.match(r"^\s*\d{1,2}\s+(.+?)\s+\d{1,3}\b", line)
        if not m:
            continue
        name = m.group(1).strip()
        for district, spellings in SI.items():
            if any(name == s or name.startswith(s + " ") for s in spellings):
                rows[district] = {"hazards": {"Flood"} if flood else {"Unspecified"}, "commenced": None}
                break
    return rows


DITWAH_HDR = re.compile(r"No\.?\s*Districts?")
RECOVERY_HDR = re.compile(r"Situation Report as at", re.I)
IMPACT_COLS = ["families_affected", "persons_affected", "deaths", "missing", "houses_fully_damaged",
               "houses_partially_damaged", "safety_centres", "families_in_centres", "persons_in_centres",
               "families_with_relatives", "persons_with_relatives"]


def read_ditwah_table(text):
    """Cyclone Ditwah reports (from 28 Nov 2025): an English table of every affected district, no hazard words.
    Reports headed 'Situation Report on <date>' were issued during the event; 'Situation Report as at ...'
    (from 27 Dec 2025) are recovery totals and are not counted as flooding."""
    if not DITWAH_HDR.search(text):
        return {}, None
    end = text.find("Total", DITWAH_HDR.search(text).end())
    table = text[DITWAH_HDR.search(text).end(): end if end > 0 else len(text)]
    recovery = bool(RECOVERY_HDR.search(text))
    haz = {"Cyclone Ditwah (recovery totals)"} if recovery else {"Cyclone Ditwah", "Flood"}
    extra = {"Puttlam": "Puttalam", "Batticola": "Batticaloa", "Mathara": "Matara", "Hambanthota": "Hambantota",
             "Kaluthara": "Kalutara"}
    names = re.findall(r"\d{1,2}\s+(" + "|".join(sorted(map(re.escape, list(EN) + list(extra)), key=len, reverse=True)) + r")\b", table)
    rows = {EN.get(n, extra.get(n)): {"hazards": set(haz), "commenced": None} for n in names}
    return rows, ("ditwah recovery table" if recovery else "ditwah table")


def ditwah_impact(folder):
    """Per-district totals from the latest Ditwah recovery report (numbers are space separated there)."""
    best = None
    for path in sorted(glob.glob(os.path.join(folder, "**", "doc.txt"), recursive=True)):
        t = open(path, encoding="utf-8").read()
        if DITWAH_HDR.search(t) and RECOVERY_HDR.search(t) and "Ditwah" in t:
            best = (path, t)
    if not best:
        return pd.DataFrame()
    path, t = best
    num = r"([\d,]+|-)"
    rows = []
    for m in re.finditer(r"\d{1,2}\s+(" + "|".join(sorted(map(re.escape, EN), key=len, reverse=True)) + r")\s+"
                         + r"\s+".join([num] * len(IMPACT_COLS)), t):
        vals = [0 if v == "-" else int(v.replace(",", "")) for v in m.groups()[1:]]
        rows.append({"district": EN[m.group(1)], **dict(zip(IMPACT_COLS, vals))})
    df = pd.DataFrame(rows)
    df.insert(0, "source_report", os.path.basename(os.path.dirname(path)))
    return df


def parse_reports(folder):
    records, report = [], []
    for path in sorted(glob.glob(os.path.join(folder, "**", "doc.json"), recursive=True)):
        meta = json.load(open(path, encoding="utf-8"))
        txt = os.path.join(os.path.dirname(path), "doc.txt")
        text = open(txt, encoding="utf-8").read() if os.path.exists(txt) else ""
        rows, how = read_ditwah_table(text)
        if not rows:
            rows, how = read_english(text), "english"
        if not rows:
            rows, how = read_english_scrambled(text), "english (row order scrambled)"
        if not rows:
            rows, how = read_sinhala(text), "sinhala"
        if not rows:
            how = "empty pdf text" if len(text) < 300 else ("no events (Nill)" if "Nill" in text else "no district rows")
        report.append({"doc_id": meta["doc_id"], "date": meta["date_str"], "time": meta.get("time_str"),
                       "description": meta.get("description", "").strip(), "read_as": how, "districts": len(rows)})
        for district, r in rows.items():
            records.append({
                "report_date": meta["date_str"], "report_time": meta.get("time_str"), "doc_id": meta["doc_id"],
                "district": district, "hazards": "; ".join(sorted(r["hazards"])),
                "flood": any(h in ("Flood", "Flash Flood") for h in r["hazards"]),
                "commenced": r["commenced"], "read_as": how,
            })
    return pd.DataFrame(records), pd.DataFrame(report)


def build_events(rec, max_gap_days=2):
    """Join flood reports for the same district that are at most `max_gap_days` apart into one event."""
    f = rec[rec["flood"]].copy()
    f["report_date"] = pd.to_datetime(f["report_date"])
    f["commenced"] = pd.to_datetime(f["commenced"], errors="coerce")
    events = []
    for district, d in f.sort_values("report_date").groupby("district"):
        start = prev = None
        group = []
        for _, r in d.iterrows():
            if prev is not None and (r["report_date"] - prev).days > max_gap_days:
                events.append((district, group))
                group = []
            group.append(r)
            prev = r["report_date"]
        if group:
            events.append((district, group))
    out = []
    for district, g in events:
        g = pd.DataFrame(g)
        first_report = g["report_date"].min()
        commenced = g["commenced"].dropna()
        # trust a printed start date only if it is within 30 days before the first report
        commenced = commenced[(commenced <= first_report) & (commenced >= first_report - timedelta(days=30))]
        out.append({
            "district": district,
            "event_start": (commenced.min() if len(commenced) else first_report).date(),
            "start_source": "printed start date" if len(commenced) else "first report",
            "first_report": first_report.date(), "last_report": g["report_date"].max().date(),
            "reports": len(g), "hazards": "; ".join(sorted(set("; ".join(g["hazards"]).split("; ")))),
        })
    ev = pd.DataFrame(out)
    # DMC skips days between reports, so one flood can come out as several pieces with the same or
    # overlapping dates: merge pieces of the same district that overlap (or are within max_gap_days)
    merged = []
    for district, d in ev.sort_values(["district", "event_start", "last_report"]).groupby("district"):
        cur = None
        for _, r in d.iterrows():
            r = r.to_dict()
            if cur and pd.Timestamp(r["event_start"]) <= pd.Timestamp(cur["last_report"]) + timedelta(days=max_gap_days):
                cur["last_report"] = max(cur["last_report"], r["last_report"])
                cur["first_report"] = min(cur["first_report"], r["first_report"])
                cur["reports"] += r["reports"]
                cur["hazards"] = "; ".join(sorted(set(cur["hazards"].split("; ")) | set(r["hazards"].split("; "))))
            else:
                if cur:
                    merged.append(cur)
                cur = r
        merged.append(cur)
    ev = pd.DataFrame(merged).sort_values(["event_start", "district"]).reset_index(drop=True)
    ev["days_reported"] = (pd.to_datetime(ev["last_report"]) - pd.to_datetime(ev["event_start"])).dt.days + 1
    ev.insert(0, "event_id", [f"E{i + 1:03d}" for i in range(len(ev))])
    return ev


# ------------------------------------------------------------------ stations -> districts
def _inside(x, y, ring):
    c = False
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[i - 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def station_districts(stations_path, districts_path):
    dist = json.load(open(districts_path, encoding="utf-8"))["features"]
    rows = []
    for s in json.load(open(stations_path, encoding="utf-8"))["features"]:
        p = s["properties"]
        x, y = p["longitude"], p["latitude"]
        name = None
        for f in dist:
            g = f["geometry"]
            polys = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
            if any(_inside(x, y, pl[0]) and not any(_inside(x, y, h) for h in pl[1:]) for pl in polys):
                name = f["properties"]["shapeName"].replace(" District", "")
                break
        rows.append({"station": " ".join(p["station"].split()), "basin": " ".join(p["basin"].split()),
                     "district": name, "latitude": y, "longitude": x})
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    a = ap.parse_args()
    raw = os.path.join(a.data, "raw")
    out = os.path.join(a.data, "interim", "sitreps")
    os.makedirs(out, exist_ok=True)

    folder = os.path.join(raw, "dmc_sitreps")
    if not glob.glob(os.path.join(folder, "**", "doc.json"), recursive=True):
        raise SystemExit(f"No situation reports found under {os.path.abspath(folder)}. "
                         "Unzip 5a_dmc_situation_reports_text_json_2025_2026_raw.zip there.")

    rec, rep = parse_reports(folder)
    rec.to_csv(os.path.join(out, "sitrep_district_records.csv"), index=False)
    rep.to_csv(os.path.join(out, "sitrep_parse_report.csv"), index=False)
    ev = build_events(rec)
    ev.to_csv(os.path.join(out, "flood_events.csv"), index=False)

    imp = ditwah_impact(folder)
    imp.to_csv(os.path.join(out, "ditwah_impact_by_district.csv"), index=False)

    sd = station_districts(os.path.join(raw, "stations", "hydrostations.geojson"),
                           os.path.join(raw, "boundaries", "lka_adm2.geojson"))
    sd.to_csv(os.path.join(out, "station_districts.csv"), index=False)

    print(f"{len(rep)} reports: " + ", ".join(f"{v} {k}" for k, v in rep["read_as"].value_counts().items()))
    print(f"{len(rec)} district records, {int(rec['flood'].sum())} with flood -> {len(ev)} flood events "
          f"in {ev['district'].nunique()} districts")
    print(f"Ditwah impact table: {len(imp)} districts, {int(imp['deaths'].sum()) if len(imp) else 0} deaths in total")
    print(f"stations mapped to districts: {sd['district'].notna().sum()} of {len(sd)}")


if __name__ == "__main__":
    main()
