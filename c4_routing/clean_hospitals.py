"""
Step 2c - Clean the OSM hospital list for Gampaha (C4 access and routing).

What it does, for every row of raw/osm/gampaha_hospitals_osm.geojson:
  * drops features that are not hospitals (pharmacy, dental surgery, channelling centre, pump house...)
  * merges duplicates (a hospital mapped as a point AND as building outlines)
  * fixes names (typos, missing "Hospital")
  * sets ownership (government / private) and facility_type
  * sets use_for_routing = True only for hospitals that admit emergency patients
    (general / teaching / base / district / divisional + private general hospitals).
    Ayurveda, specialised (mental, leprosy, eye, chest, rehab), PMCUs and dispensaries
    are kept in the list but not used as routing destinations.

Every decision is in DECISIONS below with its reason, and every input row is written to
the cleaning log, so the result can be checked and re-run. Rows not in DECISIONS (e.g. new
features after a fresh OSM download) fall back to simple name rules and are flagged for review.

Confidence levels:
  osm_tag  - taken from OSM tags
  name     - clear from the name (e.g. "Base Hospital", "Private Hospital")
  analyst  - analyst's knowledge of the hospital; VERIFY against the Ministry of Health list
  gmaps    - checked by the team on Google Maps (10 Dec 2026)
  review   - not known; check on Google Maps / MoH list before using

Run from the c4 folder:
    python scripts/clean_hospitals.py

Outputs (processed/):
    gampaha_hospitals_clean.geojson / .csv   one row per real hospital
    hospitals_cleaning_log.csv               every input row and what happened to it
    hospitals_to_verify.csv                  rows with confidence analyst/review
"""

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd

# extract_hospitals_osm.py writes to raw/osm/; after tidying, the file lives in processed/
IN_FILE = next((p for p in [Path("processed/gampaha_hospitals_osm.geojson"),
                            Path("raw/osm/gampaha_hospitals_osm.geojson")] if p.exists()),
               Path("processed/gampaha_hospitals_osm.geojson"))
OUT_DIR = Path("processed")

# facility_type -> used as a routing destination?
ROUTING = {"general": True, "private_general": True, "specialised": False,
           "ayurveda": False, "primary_care": False, "unknown": False}

# osm_id: (action, clean_name, facility_type, ownership, confidence, note)
#   action = "keep" | "drop" | ("merge", target_osm_id)
D = {}
def keep(i, name, ftype, own, conf, note=""): D[i] = ("keep", name, ftype, own, conf, note)
def drop(i, note): D[i] = ("drop", None, None, None, None, note)
def merge(i, into, note): D[i] = (("merge", into), None, None, None, None, note)

# --- government hospitals (inpatient, emergency) ---
keep(786247803, "Negombo District General Hospital", "general", "government", "name", "MoH DGH")
keep(204765569, "Gampaha District General Hospital", "general", "government", "name", "name typo 'Gamapaha' fixed")
keep(287215555, "Colombo North Teaching Hospital, Ragama", "general", "government", "name", "teaching hospital")
keep(380936230, "Wathupitiwala Base Hospital", "general", "government", "name")
keep(844674876, "Base Hospital Kiribathgoda", "general", "government", "gmaps", "Google Maps: Government hospital, open 24 h")
keep(1370719682, "Kandana Base Hospital", "general", "government", "name")
keep(4331943023, "Base Hospital Minuwangoda", "general", "government", "gmaps", "tagged 'District Hospital Minuwangoda'; Google Maps: Government hospital, 166 Veyangoda Rd")
keep(531626174, "Akaragama Divisional Hospital", "general", "government", "name")
keep(3031566819, "Radawana Divisional Hospital", "general", "government", "name")
keep(427328598, "Wijaya Kumaratunga Memorial Hospital, Seeduwa", "general", "government", "osm_tag", "operator=government; name completed")
keep(254455917, "Dompe Divisional Hospital (Type A)", "general", "government", "gmaps", "tagged 'Dompe Hospital'; Google Maps + Dompe DS site: Divisional Hospital-A, open 24 h; serious cases referred to DGH Gampaha")
keep(4084471911, "Divisional Hospital Ja-Ela", "general", "government", "gmaps", "tagged 'Jaela regional hospital'; Google Maps: Government hospital")
keep(1843565879, "Biyagama Hospital", "general", "government", "gmaps", "Google Maps: Government hospital")
# --- government primary care (outpatient) ---
keep(3537669661, "Primary Medical Care Unit - Bemmulla", "primary_care", "government", "name")
keep(424006783, "Central Dispensary - Kalagedihena", "primary_care", "government", "osm_tag")
keep(4631865301, "Government Dispensary", "primary_care", "government", "name", "spelling fixed; place name unknown")
# --- government specialised ---
keep(1370716555, "National Hospital for Respiratory Diseases, Welisara", "specialised", "government", "gmaps", "tagged 'Chest Hospital Welisara'; Google Maps: Government hospital, open 24 h")
keep(621201133, "Leprosy Hospital, Hendala", "specialised", "government", "gmaps", "state hospital (Wattala DS hospitals list); Google label 'Private' is wrong")
merge(621201132, 621201133, "tagged 'Hekitta Mental Hospital' but Google Maps shows the Leprosy Hospital here (140 m)")
keep(1370722303, "Ranaviru Sevana, Ragama", "specialised", "government", "gmaps", "tagged 'Ranwwiru Sewana Hospital'; Google Maps: physical rehabilitation centre, ~100 m from OSM point; state-run (war veterans) by analyst knowledge")
keep(288265617, "Gampaha Wickramarachchi Ayurveda Teaching Hospital", "ayurveda", "government", "name")
# --- private hospitals ---
keep(621199761, "Hemas Hospital, Wattala", "private_general", "private", "name")
keep(1268340408, "Nawaloka Hospital, Negombo", "private_general", "private", "name")
keep(1617955806, "Dissanayake Private Hospital, Negombo", "private_general", "private", "name")
keep(4350798591, "Bandaranayake Private Hospital", "private_general", "private", "name")
keep(8594968113, "Nightingale Hospital, Wattala", "private_general", "private", "gmaps", "Google Maps: Hospital, open 24 h (private by name/operation)")
keep(1370719663, "Melsta Hospitals Ragama (formerly Browns Hospital)", "private_general", "private", "gmaps", "tagged 'Browns Hospital'; renamed after Melsta Health acquired it in Feb 2020; 43 Mahabage Rd, open 24 h")
keep(2479890347, "Leesons Hospital, Ragama", "private_general", "private", "gmaps", "Google Maps: Private hospital, 33 Thewatta Rd, open 24 h")
keep(1292992413, "Arogya Hospitals (Pvt) Ltd, Gampaha", "private_general", "private", "gmaps", "tagged 'Arogya Gampaha'; Google Maps: Private hospital, 250 Colombo Rd, open 24 h")
keep(8594965862, "Government Ayurvedic Hospital, Kiribathgoda", "ayurveda", "government", "gmaps", "tagged 'Kiribathgoda hospital'; Google Maps: Government Ayurvedic Hospital")
keep(424025008, "Alpha Lanka Diabetic Hospital (Pvt) Ltd, Kalagedihena", "specialised", "private", "gmaps", "Google Maps: open 24 h; diabetes only, not a routing destination")
drop(5377921579, "'Lions Club Eye Hospital' point at Hendala: no eye hospital there on Google Maps (checked 10 Dec 2026); real one is in Kadawatha - see ADDITIONS")
keep(8594973278, "Oxford Lanka Medical (Pvt) Ltd, Peliyagoda", "private_general", "private", "gmaps", "Google Maps: Hospital (small; check it takes emergencies)")
drop(3918017664, "tagged 'ayurvedic hospital'; Google Maps: Wickramarachchi Laboratories (Pvt) Ltd, herbal medicine store")
# --- duplicates: building outlines / second points of a hospital above ---
merge(1077978329, 2479890347, "'Lessons Hospital' = Leesons Hospital, 20 m apart")
merge(1184928505, 844674876, "unnamed building of Kiribathgoda Base Hospital")
merge(1184928507, 844674876, "unnamed building of Kiribathgoda Base Hospital")
merge(366604317, 1292992413, "unnamed building at Arogya Hospital (40 m)")
merge(1557628817, 1370716555, "unnamed building of Welisara Chest Hospital (100 m)")
merge(1557602667, 1370716555, "unnamed building in Welisara hospital compound (300 m)")
merge(1556805736, 1370722303, "unnamed building at Ranaviru Sevana (110 m)")
merge(3710409771, 1526449609, "same unnamed place mapped twice (3 m)")
# --- not hospitals ---
drop(424238163, "'water pump house' - not a hospital")
drop(844679663, "Lanka Pharmacy - pharmacy")
drop(2910342845, "Dental Surgeon Private - dental clinic")
drop(287220253, "St. Annes Channelling Center - outpatient channelling")
drop(11473336964, "Family medical clinic & diabetes centre - GP clinic")
drop(381412653, "Ayurvedic Medicine Center - clinic, not a hospital")
drop(378083022, "Ruwanara Ayurwedic Medical Center - clinic, not a hospital")
# --- unnamed / generic: kept for checking, not used for routing ---
# checked on Google Maps 10 Dec 2026: no hospital found at these points -> removed
for i in [3842184472, 511828876, 477612972, 1526449609, 377575159,
          10218912917, 6754747985, 5248273022, 14189400034, 14188905035]:
    drop(i, "unnamed/generic OSM point; no hospital found on Google Maps (checked 10 Dec 2026)")


# Hospitals missing from OSM, added by hand (lat/lon from Google Maps, checked by the team).
# (hospital_id is assigned automatically; set lat/lon to None to leave a row out)
ADDITIONS = [
    {"name": "Lions Golden Jubilee Eye Hospital, Kadawatha", "facility_type": "specialised",
     "ownership": "private", "confidence": "gmaps", "lat": 7.004425, "lon": 79.949859,
     "note": "not in OSM; 175/14 New Kandy Rd, Kadawatha; charity eye hospital, open until 5 pm"},
]


def fallback(row):
    """For rows not in DECISIONS (new OSM features)."""
    name = str(row.get("name") or "")
    low = name.lower()
    if any(w in low for w in ["pharmacy", "dental", "channel", "laboratory", " lab"]):
        return ("drop", None, None, None, None, "auto: not a hospital (name rule)")
    if any(w in low for w in ["base hospital", "general hospital", "divisional hospital", "teaching"]):
        return ("keep", name, "general", "government", "name", "auto: new row")
    if "private" in low:
        return ("keep", name, "private_general", "private", "name", "auto: new row")
    return ("keep", name or None, "unknown", row.get("ownership", "unknown"), "review", "auto: new row, not reviewed")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--input", default=str(IN_FILE))
    p.add_argument("--graph", default="processed/gampaha_drive.graphml",
                   help="road graph; each hospital gets its nearest road node (skip with --graph none)")
    args = p.parse_args()

    gdf = gpd.read_file(args.input)
    gdf["osm_id"] = gdf["osm_id"].astype("int64")
    ids = set(gdf["osm_id"])

    log, kept = [], {}
    for _, r in gdf.iterrows():
        dec = D.get(r["osm_id"]) or fallback(r)
        action, name, ftype, own, conf, note = dec
        if isinstance(action, tuple):                      # merge
            target = action[1]
            if target not in ids:                          # target vanished -> keep for review
                action, name, ftype, own, conf = "keep", r.get("name"), "unknown", "unknown", "review"
                note += " (merge target missing - kept)"
            else:
                log.append({"osm_id": r["osm_id"], "osm_name": r.get("name"), "action": f"merged into {target}",
                            "clean_name": None, "note": note})
                continue
        if action == "drop":
            log.append({"osm_id": r["osm_id"], "osm_name": r.get("name"), "action": "dropped",
                        "clean_name": None, "note": note})
            continue
        kept[r["osm_id"]] = {
            "osm_id": r["osm_id"], "osm_type": r.get("osm_type"),
            "name": name if name else r.get("name"), "osm_name": r.get("name"),
            "facility_type": ftype, "ownership": own,
            "use_for_routing": ROUTING.get(ftype, False) and conf != "review",
            "confidence": conf, "note": note,
            "merged_osm_ids": "", "geometry": r.geometry,
        }
        log.append({"osm_id": r["osm_id"], "osm_name": r.get("name"), "action": "kept",
                    "clean_name": name, "note": note})

    # record merged ids on the kept row
    for entry in log:
        if str(entry["action"]).startswith("merged into"):
            target = int(entry["action"].split()[-1])
            if target in kept:
                kept[target]["merged_osm_ids"] = ";".join(
                    filter(None, [kept[target]["merged_osm_ids"], str(entry["osm_id"])]))

    rows = list(kept.values())
    from shapely.geometry import Point
    for a in ADDITIONS:
        if a["lat"] is None or a["lon"] is None:
            print(f"  skipped manual addition without coordinates: {a['name']}")
            continue
        rows.append({"osm_id": None, "osm_type": "manual", "name": a["name"], "osm_name": None,
                     "facility_type": a["facility_type"], "ownership": a["ownership"],
                     "use_for_routing": ROUTING.get(a["facility_type"], False) and a["confidence"] != "review",
                     "confidence": a["confidence"], "note": a["note"], "merged_osm_ids": "",
                     "geometry": Point(a["lon"], a["lat"])})
        log.append({"osm_id": None, "osm_name": None, "action": "added by hand", "clean_name": a["name"], "note": a["note"]})
    out = gpd.GeoDataFrame(rows, crs=gdf.crs)
    out = out.sort_values(["use_for_routing", "facility_type", "name"],
                          ascending=[False, True, True], na_position="last").reset_index(drop=True)
    out.insert(0, "hospital_id", [f"C4H{k:03d}" for k in range(1, len(out) + 1)])
    out["lat"] = out.geometry.y.round(6)
    out["lon"] = out.geometry.x.round(6)
    out["source"] = "OSM (Geofabrik sri-lanka-261208)"
    out["maps_link"] = "https://www.google.com/maps?q=" + out["lat"].astype(str) + "," + out["lon"].astype(str)

    # link each hospital to the nearest junction of the road graph (routing start/end point)
    if args.graph != "none" and Path(args.graph).exists():
        import osmnx as ox
        print("Linking hospitals to the road graph ...")
        G = ox.load_graphml(args.graph)
        Gp = ox.project_graph(G)
        pts = out.to_crs(Gp.graph["crs"]).geometry
        nodes, dist = ox.distance.nearest_nodes(Gp, pts.x.values, pts.y.values, return_dist=True)
        out["road_node"] = nodes
        out["road_snap_m"] = [round(float(d)) for d in dist]
        far = out[out["road_snap_m"] > 300]
        if len(far):
            print(f"  {len(far)} hospital(s) more than 300 m from a drivable road:",
                  far[["name", "road_snap_m"]].to_dict("records"))
    else:
        print("Road graph not found - skipping road_node (run again once the graph is in processed/)")

    OUT_DIR.mkdir(exist_ok=True)
    out.to_file(OUT_DIR / "gampaha_hospitals_clean.geojson", driver="GeoJSON")
    out.drop(columns="geometry").to_csv(OUT_DIR / "gampaha_hospitals_clean.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(log).to_csv(OUT_DIR / "hospitals_cleaning_log.csv", index=False, encoding="utf-8-sig")
    check = out[out["confidence"].isin(["analyst", "review"])]
    check.drop(columns="geometry").to_csv(OUT_DIR / "hospitals_to_verify.csv", index=False, encoding="utf-8-sig")

    lg = pd.DataFrame(log)
    print(f"Input rows: {len(gdf)}")
    print(f"  dropped (not hospitals): {(lg['action'] == 'dropped').sum()}")
    print(f"  merged duplicates:       {lg['action'].str.startswith('merged').sum()}")
    print(f"  kept:                    {len(out)}")
    print(f"Routing destinations (use_for_routing): {int(out['use_for_routing'].sum())}")
    print("By type:", out["facility_type"].value_counts().to_dict())
    print("By ownership:", out["ownership"].value_counts().to_dict())
    print(f"To verify (analyst/review): {len(check)} -> processed/hospitals_to_verify.csv")


if __name__ == "__main__":
    main()
