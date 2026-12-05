"""
C1 - Clean the map layers shared with C3: gauge stations, river basins and rivers.

Input : data/raw/stations/hydrostations.geojson     Irrigation Dept hydrostations layer (dataset 2)
        data/raw/gis/river_basins.geojson            Irrigation Dept river_basins layer, 727 polygons (dataset 6)
        data/raw/gis/rivers_part1.geojson            Irrigation Dept rivers layer, first 2,000 lines
        data/raw/gis/rivers_part2.geojson            ... remaining 1,379 lines
        data/raw/boundaries/lka_adm2.geojson         geoBoundaries districts (CC BY 4.0)
Output: data/clean/gis/
          stations.geojson / stations.csv   42 stations: basin, district, unit, thresholds in metres
          river_basins.geojson              727 basins with id, name, area, gauge stations inside
          rivers.geojson                    3,379 river lines with id, length and the basin they are in
          basins_summary.csv                one row per basin name: polygons, area, rivers, stations
          gis_log.txt                       what was checked and fixed

What is fixed
  - Google Earth leftover columns (FolderPath, SymbolID, PopupInfo ...) are dropped.
  - Basin names: 612 polygons are called "Placemark" (no name) -> "Unnamed", kept with named = false.
  - Station basin names are trimmed, and 3 spellings are matched to the basin layer
    (Malwathu Oya = Aruvi Aru, Mee Oya = Mi Oya, Aththanagalu Oya = Attanagalu Oya).
  - Feet stations (Nagalagam Street) are converted to metres.
  - Rivers have no names in the source; each line gets the basin its middle point falls in.

Station flood thresholds here come from the station layer, which is rounded / out of date for 30 stations.
For flood status always use the per-reading thresholds in data/clean/gauge_history.csv.

Usage:
    python c1_ingestion/parsers/gis_layers.py --data data
"""
import argparse
import json
import math
import os

import pandas as pd

FT_TO_M = 0.3048
# station layer basin name -> basin layer name, where they are spelt differently
BASIN_ALIASES = {"Malwathu Oya": "Aruvi Aru", "Mee Oya": "Mi Oya", "Aththanagalu Oya": "Attanagalu Oya"}
DROP = {"OID_", "FolderPath", "SymbolID", "AltMode", "Base", "Clamped", "Extruded", "Snippet", "PopupInfo",
        "Shape_Leng", "Shape_Area"}


# ------------------------------------------------------------------ geometry helpers (no extra packages)
def _inside_ring(x, y, ring):
    c = False
    for i in range(len(ring)):
        x1, y1 = ring[i]
        x2, y2 = ring[i - 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def _polygons(geom):
    return [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]


def _bbox(geom):
    xs = [p[0] for pl in _polygons(geom) for p in pl[0]]
    ys = [p[1] for pl in _polygons(geom) for p in pl[0]]
    return min(xs), min(ys), max(xs), max(ys)


def point_in(x, y, geom, bbox=None):
    if bbox and not (bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]):
        return False
    return any(_inside_ring(x, y, pl[0]) and not any(_inside_ring(x, y, h) for h in pl[1:])
               for pl in _polygons(geom))


def line_length_km(coords):
    total = 0.0
    for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
        p1, p2 = math.radians(y1), math.radians(y2)
        dp, dl = p2 - p1, math.radians(x2 - x1)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        total += 2 * 6371.0 * math.asin(math.sqrt(a))
    return total


def midpoint(coords):
    """Point halfway along the line (by length)."""
    half, run = line_length_km(coords) / 2, 0.0
    for a, b in zip(coords, coords[1:]):
        seg = line_length_km([a, b])
        if run + seg >= half and seg > 0:
            t = (half - run) / seg
            return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
        run += seg
    return coords[len(coords) // 2]


def load(path):
    if not os.path.exists(path):
        raise SystemExit(f"Missing input: {os.path.abspath(path)}")
    return json.load(open(path, encoding="utf-8"))


def find(x, y, features, boxes):
    for f, b in zip(features, boxes):
        if point_in(x, y, f["geometry"], b):
            return f
    return None


def write_geojson(path, features):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": features}, fh)


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    a = ap.parse_args()
    raw, out = os.path.join(a.data, "raw"), os.path.join(a.data, "clean", "gis")
    os.makedirs(out, exist_ok=True)
    log = []

    basins = load(os.path.join(raw, "gis", "river_basins.geojson"))["features"]
    rivers = load(os.path.join(raw, "gis", "rivers_part1.geojson"))["features"] + \
        load(os.path.join(raw, "gis", "rivers_part2.geojson"))["features"]
    stations = load(os.path.join(raw, "stations", "hydrostations.geojson"))["features"]
    districts = load(os.path.join(raw, "boundaries", "lka_adm2.geojson"))["features"]
    log.append(f"loaded: {len(basins)} basin polygons, {len(rivers)} river lines, {len(stations)} stations, "
               f"{len(districts)} districts")
    if len(rivers) != 3379:
        log.append(f"WARNING: expected 3,379 river lines, got {len(rivers)} - re-download both river parts")

    # ---- basins
    basin_feats = []
    for f in basins:
        p = f["properties"]
        name = " ".join(str(p.get("Name", "")).split())
        named = bool(name) and name != "Placemark"
        basin_feats.append({"type": "Feature", "geometry": f["geometry"], "properties": {
            "basin_id": f"B{p['FID']:04d}", "basin_name": name if named else "Unnamed", "named": named,
            "area_km2": round(p["Shape__Area"] / 1e6, 3), "stations": []}})
    bboxes = [_bbox(f["geometry"]) for f in basin_feats]
    dboxes = [_bbox(f["geometry"]) for f in districts]
    log.append(f"basins: {sum(f['properties']['named'] for f in basin_feats)} named polygons "
               f"({len({f['properties']['basin_name'] for f in basin_feats if f['properties']['named']})} basin names), "
               f"{sum(not f['properties']['named'] for f in basin_feats)} unnamed 'Placemark' polygons kept as 'Unnamed'")

    # ---- stations
    rows, st_feats, mismatches = [], [], []
    for s in stations:
        p = s["properties"]
        x, y = p["longitude"], p["latitude"]
        basin = " ".join(str(p["basin"]).split())
        unit = str(p.get("Unit") or "m").strip().lower()
        k = FT_TO_M if unit == "ft" else 1.0
        poly = find(x, y, basin_feats, bboxes)
        poly_name = poly["properties"]["basin_name"] if poly else None
        expected = BASIN_ALIASES.get(basin, basin)
        if poly_name is None or poly_name.lower() != expected.lower():
            mismatches.append(f"{p['station']}: table '{basin}', polygon '{poly_name}'")
        if poly:
            poly["properties"]["stations"].append(" ".join(p["station"].split()))
        dist = find(x, y, districts, dboxes)
        row = {
            "station": " ".join(p["station"].split()), "basin": basin,
            "basin_layer_name": poly_name, "basin_id": poly["properties"]["basin_id"] if poly else None,
            "tributary": " ".join(str(p.get("Tributory") or "").split()) or None,
            "district": dist["properties"]["shapeName"].replace(" District", "") if dist else None,
            "latitude": y, "longitude": x, "unit_original": unit,
            "alert_level_m_layer": None if p.get("Alert_Level") is None else round(p["Alert_Level"] * k, 3),
            "minor_flood_level_m_layer": None if p.get("Minor_Flood_Level") is None else round(p["Minor_Flood_Level"] * k, 3),
            "major_flood_level_m_layer": None if p.get("Major_Flood_Level") is None else round(p["Major_Flood_Level"] * k, 3),
            "elevation_m_msl": p.get("Elivation_m_MSL"),
        }
        rows.append(row)
        st_feats.append({"type": "Feature", "geometry": s["geometry"], "properties": row})
    log.append(f"stations: {len(stations) - len(mismatches)} of {len(stations)} sit inside their own basin polygon"
               + ("" if not mismatches else "; check: " + " | ".join(mismatches)))
    log.append(f"stations: {sum(r['district'] is not None for r in rows)} of {len(rows)} matched to a district; "
               f"{sum(r['unit_original'] == 'ft' for r in rows)} converted from feet")

    # ---- rivers
    river_feats, no_basin = [], 0
    for f in rivers:
        p, coords = f["properties"], f["geometry"]["coordinates"]
        mx, my = midpoint(coords)
        poly = find(mx, my, basin_feats, bboxes)
        no_basin += poly is None
        river_feats.append({"type": "Feature", "geometry": f["geometry"], "properties": {
            "river_id": f"R{p['FID']:04d}", "length_km": round(line_length_km(coords), 3),
            "basin_id": poly["properties"]["basin_id"] if poly else None,
            "basin_name": poly["properties"]["basin_name"] if poly else None}})
    ids = [f["properties"]["river_id"] for f in river_feats]
    log.append(f"rivers: {len(river_feats)} lines, {len(ids) - len(set(ids))} duplicate ids, "
               f"{round(sum(f['properties']['length_km'] for f in river_feats))} km in total, "
               f"{no_basin} with their middle outside every basin polygon (on the coast or a border)")

    # ---- write
    for f in basin_feats:
        f["properties"]["stations"] = ", ".join(f["properties"]["stations"]) or None
    write_geojson(os.path.join(out, "river_basins.geojson"), basin_feats)
    write_geojson(os.path.join(out, "rivers.geojson"), river_feats)
    write_geojson(os.path.join(out, "stations.geojson"), st_feats)
    pd.DataFrame(rows).to_csv(os.path.join(out, "stations.csv"), index=False)

    b = pd.DataFrame([f["properties"] for f in basin_feats])
    r = pd.DataFrame([f["properties"] for f in river_feats])
    summary = b.groupby("basin_name").agg(polygons=("basin_id", "size"), area_km2=("area_km2", "sum"),
                                          stations=("stations", lambda s: ", ".join(x for x in s if isinstance(x, str)) or None))
    summary = summary.join(r.groupby("basin_name").agg(river_lines=("river_id", "size"),
                                                      river_km=("length_km", "sum")))
    summary["area_km2"] = summary["area_km2"].round(1)
    summary["river_km"] = summary["river_km"].round(1)
    summary.sort_values("area_km2", ascending=False).to_csv(os.path.join(out, "basins_summary.csv"))
    log.append(f"basins with a gauge station: {summary['stations'].notna().sum()} of {len(summary) - 1} named basins")

    with open(os.path.join(out, "gis_log.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(log) + "\n")
    print("\n".join(log))


if __name__ == "__main__":
    main()
