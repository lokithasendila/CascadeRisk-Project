"""
Step 2b - Merge OSM hospitals with the NSDI hospital layer into one clean list.

Matching rule (both sources -> one row):
  * within 300 m AND names similar (>= 0.6), or
  * within 75 m (same compound, even if names are written differently), or
  * within 1.5 km AND names very similar (>= 0.85, e.g. different pin on the same hospital)
Anything else is kept as "osm only" or "nsdi only". Doubtful matches get needs_review = True.

Run from the project root:
    python merge_hospitals.py --nsdi "raw/nsdi/<your hospital file>.shp"
    (add --name-col NAME if it picks the wrong name column; --type-col for gov/private column)

Outputs (processed/):
    gampaha_hospitals.geojson / .csv     final list, one row per hospital
    hospitals_needs_review.csv           rows to check by hand
"""

import argparse
import re
from difflib import SequenceMatcher
from pathlib import Path

import geopandas as gpd
import pandas as pd

OSM_FILE = Path("raw/osm/gampaha_hospitals_osm.geojson")
BOUNDARY = Path("raw/osm/gampaha_boundary.gpkg")
OUT_DIR = Path("processed")
METRIC_CRS = 32644  # UTM 44N, metres

ABBREV = {r"\bdh\b": "divisional hospital", r"\bbh\b": "base hospital",
          r"\bdgh\b": "district general hospital", r"\bgh\b": "general hospital",
          r"\bth\b": "teaching hospital", r"\bpmcu\b": "primary medical care unit",
          r"\bhosp\b": "hospital", r"\bpvt\b": "private"}
GOV_WORDS = ["base hospital", "divisional hospital", "district general", "general hospital",
             "teaching hospital", "primary medical care", "rural hospital", "government",
             "national hospital", "ministry of health", "provincial"]
PVT_WORDS = ["private", "nursing home", "ltd", "medicare", "hemas", "asiri", "nawaloka",
             "durdans", "lanka hospitals"]


def norm_name(s):
    s = str(s or "").lower()
    for pat, rep in ABBREV.items():
        s = re.sub(pat, rep, s)
    s = re.sub(r"[^a-z0-9඀-෿ ]", " ", s)   # keep Sinhala letters too
    return " ".join(sorted(s.split()))               # word order doesn't matter


def similarity(a, b):
    a, b = norm_name(a), norm_name(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def ownership_from_text(text):
    t = str(text or "").lower()
    if any(w in t for w in ["gov", "public", "state", "moh"]) or any(w in t for w in GOV_WORDS):
        return "government"
    if any(w in t for w in PVT_WORDS) or "pvt" in t:
        return "private"
    return "unknown"


def pick_col(gdf, wanted, keywords):
    if wanted:
        if wanted not in gdf.columns:
            raise SystemExit(f"Column '{wanted}' not in NSDI file. Columns: {list(gdf.columns)}")
        return wanted
    for c in gdf.columns:
        if any(k in c.lower() for k in keywords):
            return c
    return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--nsdi", required=True, help="NSDI hospital layer (.shp/.gpkg/.geojson)")
    p.add_argument("--layer", default=None, help="layer name, if the NSDI file is a multi-layer .gpkg")
    p.add_argument("--name-col", default=None)
    p.add_argument("--type-col", default=None, help="NSDI column saying government/private, if any")
    p.add_argument("--osm", default=str(OSM_FILE))
    p.add_argument("--no-clip", action="store_true", help="don't clip NSDI to Gampaha")
    args = p.parse_args()

    osm = gpd.read_file(args.osm).to_crs(METRIC_CRS)
    nsdi = gpd.read_file(args.nsdi, layer=args.layer) if args.layer else gpd.read_file(args.nsdi)
    if nsdi.crs is None:
        raise SystemExit("NSDI file has no CRS (.prj missing). Tell me and we'll set it by hand.")
    print(f"NSDI file CRS: {nsdi.crs.to_string()}, {len(nsdi)} rows, columns: {list(nsdi.columns)}")
    nsdi = nsdi.to_crs(METRIC_CRS)
    nsdi["geometry"] = nsdi.geometry.representative_point()

    if not args.no_clip and BOUNDARY.exists():
        district = gpd.read_file(BOUNDARY).to_crs(METRIC_CRS).geometry.union_all()
        before = len(nsdi)
        nsdi = nsdi[nsdi.within(district.buffer(200))].copy()  # 200 m slack for edge cases
        print(f"Clipped NSDI to Gampaha: {before} -> {len(nsdi)} rows")

    name_col = pick_col(nsdi, args.name_col, ["name", "hosp", "inst", "facility"])
    type_col = pick_col(nsdi, args.type_col, ["type", "owner", "categ", "class", "sector"])
    print(f"Using NSDI name column: {name_col!r}, type column: {type_col!r}")
    if name_col is None:
        raise SystemExit("Couldn't find a name column - rerun with --name-col <column>.")

    nsdi = nsdi.reset_index(drop=True)
    osm = osm.reset_index(drop=True)

    # ---- candidate pairs within 1.5 km, scored ----
    pairs = []
    for i, n in nsdi.iterrows():
        d = osm.geometry.distance(n.geometry)
        for j in d[d <= 1500].index:
            dist = float(d[j])
            sim = similarity(n[name_col], osm.at[j, "name"])
            ok = (dist <= 300 and sim >= 0.6) or dist <= 75 or sim >= 0.85
            if ok:
                # score: name similarity matters most, distance breaks ties
                pairs.append((sim - dist / 3000, i, j, dist, sim))

    # greedy one-to-one matching, best pairs first
    pairs.sort(reverse=True)
    used_n, used_o, matches = set(), set(), []
    for score, i, j, dist, sim in pairs:
        if i not in used_n and j not in used_o:
            used_n.add(i); used_o.add(j); matches.append((i, j, dist, sim))

    rows = []
    for i, j, dist, sim in matches:
        n, o = nsdi.loc[i], osm.loc[j]
        own_n = ownership_from_text(n[type_col]) if type_col else "unknown"
        if own_n == "unknown":
            own_n = ownership_from_text(n[name_col])
        own_o = o.get("ownership", "unknown")
        ownership = own_n if own_n != "unknown" else own_o
        rows.append({
            "name": n[name_col] if pd.notna(n[name_col]) else o.get("name"),
            "name_osm": o.get("name"), "name_nsdi": n[name_col],
            "ownership": ownership,
            "source": "both",
            "osm_id": o.get("osm_id"), "nsdi_row": i,
            "nsdi_type": n[type_col] if type_col else None,
            "match_distance_m": round(dist), "name_similarity": round(sim, 2),
            "needs_review": bool(sim < 0.6 or dist > 300 or
                                 (own_n != "unknown" and own_o != "unknown" and own_n != own_o)),
            "geometry": n.geometry,   # NSDI position preferred (official)
        })
    for i in set(nsdi.index) - used_n:
        n = nsdi.loc[i]
        own = ownership_from_text(n[type_col]) if type_col else "unknown"
        if own == "unknown":
            own = ownership_from_text(n[name_col])
        rows.append({"name": n[name_col], "name_osm": None, "name_nsdi": n[name_col],
                     "ownership": own, "source": "nsdi_only", "osm_id": None, "nsdi_row": i,
                     "nsdi_type": n[type_col] if type_col else None,
                     "match_distance_m": None, "name_similarity": None,
                     "needs_review": own == "unknown", "geometry": n.geometry})
    for j in set(osm.index) - used_o:
        o = osm.loc[j]
        rows.append({"name": o.get("name"), "name_osm": o.get("name"), "name_nsdi": None,
                     "ownership": o.get("ownership", "unknown"), "source": "osm_only",
                     "osm_id": o.get("osm_id"), "nsdi_row": None, "nsdi_type": None,
                     "match_distance_m": None, "name_similarity": None,
                     # OSM-only and unnamed or unknown owner -> check it's a real hospital
                     "needs_review": pd.isna(o.get("name")) or o.get("ownership") == "unknown",
                     "geometry": o.geometry})

    out = gpd.GeoDataFrame(rows, crs=METRIC_CRS).to_crs("EPSG:4326")
    for c in ("osm_id", "nsdi_row", "match_distance_m"):
        out[c] = pd.to_numeric(out[c], errors="coerce").astype("Int64")
    out["lat"] = out.geometry.y.round(6)
    out["lon"] = out.geometry.x.round(6)
    out = out.sort_values(["source", "name"], na_position="last").reset_index(drop=True)
    out.insert(0, "hospital_id", [f"H{k:04d}" for k in range(1, len(out) + 1)])

    OUT_DIR.mkdir(exist_ok=True)
    out.to_file(OUT_DIR / "gampaha_hospitals.geojson", driver="GeoJSON")
    out.drop(columns="geometry").to_csv(OUT_DIR / "gampaha_hospitals.csv", index=False, encoding="utf-8-sig")
    out[out["needs_review"]].drop(columns="geometry").to_csv(
        OUT_DIR / "hospitals_needs_review.csv", index=False, encoding="utf-8-sig")

    print(f"\nFinal list: {len(out)} hospitals")
    print("  by source:", out["source"].value_counts().to_dict())
    print("  by ownership:", out["ownership"].value_counts().to_dict())
    print(f"  needs review: {int(out['needs_review'].sum())}  -> processed/hospitals_needs_review.csv")


if __name__ == "__main__":
    main()
