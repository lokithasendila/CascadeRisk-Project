"""
Download the NSDI "Hospitals" layer (Disaster Management Dept / Survey Dept, 2019, 1:50,000)
from the NSDI ArcGIS map service into a GeoJSON file.

Run from the project root (venv active):
    python fetch_nsdi_hospitals.py
    python fetch_nsdi_hospitals.py --token YOUR_TOKEN   # only if the service needs a login

Output:
    raw/nsdi/hospitals_nsdi.geojson     whole of Sri Lanka (the merge script clips to Gampaha)
    raw/nsdi/hospitals_nsdi_layer_info.json   field list + service details (for the report)
"""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests

LAYER_URL = "https://gisapps.nsdi.gov.lk/server/rest/services/SLNSDI/Health/MapServer/1"
OUT_DIR = Path("raw/nsdi")
CHUNK = 500
HEADERS = {"User-Agent": "Mozilla/5.0 (academic project, IIT Sri Lanka)"}


def get_json(url, params, token):
    params = dict(params)
    if token:
        params["token"] = token
    r = requests.get(url, params=params, headers=HEADERS, timeout=120)
    r.raise_for_status()
    if "json" not in r.headers.get("Content-Type", "") and not r.text.lstrip().startswith("{"):
        raise SystemExit("The server returned a web page instead of data - the layer probably needs "
                         "a login. Try the ?f=pjson link in your browser and tell Claude what you see.")
    data = r.json()
    if "error" in data:
        raise SystemExit(f"Server error: {data['error']}")
    return data


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=LAYER_URL)
    p.add_argument("--token", default=None)
    args = p.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Layer details (name, fields, CRS) - saved for the report
    info = get_json(args.url, {"f": "json"}, args.token)
    print(f"Layer: {info.get('name')}  geometry: {info.get('geometryType')}  "
          f"maxRecordCount: {info.get('maxRecordCount')}")
    print("Fields:", [f["name"] for f in info.get("fields", [])])
    if "Query" not in info.get("capabilities", "Query"):
        raise SystemExit("This layer doesn't allow queries, so the points can't be downloaded.")
    with open(OUT_DIR / "hospitals_nsdi_layer_info.json", "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2, ensure_ascii=False)

    # 2. All feature IDs, then download in chunks (works even if the server caps results)
    ids = get_json(f"{args.url}/query", {"where": "1=1", "returnIdsOnly": "true", "f": "json"},
                   args.token).get("objectIds") or []
    ids = sorted(ids)
    print(f"{len(ids)} hospitals in the layer, downloading in chunks of {CHUNK} ...")

    parts = []
    for k in range(0, len(ids), CHUNK):
        chunk = ids[k:k + CHUNK]
        gj = get_json(f"{args.url}/query", {
            "objectIds": ",".join(map(str, chunk)),
            "outFields": "*", "returnGeometry": "true",
            "outSR": "4326", "f": "geojson",
        }, args.token)
        if gj.get("features"):
            parts.append(gpd.GeoDataFrame.from_features(gj["features"], crs="EPSG:4326"))
        print(f"  {min(k + CHUNK, len(ids))}/{len(ids)}")

    if not parts:
        raise SystemExit("No features came back.")
    gdf = pd.concat(parts, ignore_index=True)
    gdf = gpd.GeoDataFrame(gdf, geometry="geometry", crs="EPSG:4326")
    gdf["nsdi_downloaded_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    gdf.to_file(OUT_DIR / "hospitals_nsdi.geojson", driver="GeoJSON")

    print(f"\nSaved {len(gdf)} hospitals to {OUT_DIR / 'hospitals_nsdi.geojson'}")
    print(gdf.drop(columns="geometry").head(5).to_string())


if __name__ == "__main__":
    main()
