"""
C3 - join Census 2024 GN population and housing to the Gampaha GN boundaries.

Usage (inside the c3env virtual environment):
    python check_census_join.py RAW_FOLDER OUT_FOLDER

    RAW_FOLDER: folder with gn_gampaha.geojson, gn_population_2024.xlsx, gn_housing_2024.xlsx
    OUT_FOLDER: where to write the joined files (created if missing)

Join key: district code (2 digits) + DS code (2 digits) + GN code (3 digits),
e.g. Gampaha 12, DS 09, GN 490 -> 1209490, which equals admin_code in SL_GND.

Outputs:
    gn_gampaha_census.csv      one row per GN division with population + households (no geometry)
    gn_gampaha_census.geojson  boundaries with the census columns added
    join_report.txt            what matched and what did not
"""
import json
import sys
from pathlib import Path

import pandas as pd

GAMPAHA = 12

POP_COLS = [
    "prov_code", "prov_name", "dist_code", "dist_name", "ds_code", "ds_name",
    "gn_code", "gn_name", "gn_number",
    "pop_total", "pop_male", "pop_female",
    "age_total", "age_0_14", "age_15_59", "age_60_64", "age_65_plus",
]
HOUSE_COLS = [
    "prov_code", "prov_name", "dist_code", "dist_name", "ds_code", "ds_name",
    "gn_code", "gn_name", "gn_number", "households",
]


def read_census(path, cols):
    # Rows 0-4 are the title, the header and the sub-header; data start at row 5.
    df = pd.read_excel(path, header=None, skiprows=5)
    df = df.iloc[:, : len(cols)]
    df.columns = cols
    for c in ["dist_code", "ds_code", "gn_code"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["dist_code", "ds_code", "gn_code"])  # drops blank and total rows
    for c in ["dist_code", "ds_code", "gn_code"]:
        df[c] = df[c].astype(int)
    df = df[df["dist_code"] == GAMPAHA].copy()
    df["admin_code"] = df["dist_code"] * 100000 + df["ds_code"] * 1000 + df["gn_code"]
    return df


def main(raw, out):
    raw, out = Path(raw), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    report = []

    def say(line=""):
        print(line)
        report.append(line)

    pop = read_census(raw / "gn_population_2024.xlsx", POP_COLS)
    house = read_census(raw / "gn_housing_2024.xlsx", HOUSE_COLS)
    gj = json.load(open(raw / "gn_gampaha.geojson", encoding="utf-8"))

    bnd = pd.DataFrame([f["properties"] for f in gj["features"]])
    bnd["admin_code"] = pd.to_numeric(bnd["admin_code"], errors="coerce").astype("Int64")

    say("=== Counts ===")
    say(f"Boundaries (GN polygons):     {len(bnd)}")
    say(f"Census population rows:       {len(pop)}")
    say(f"Census housing rows:          {len(house)}")
    say(f"Gampaha population total:     {int(pop['pop_total'].sum()):,}")
    say(f"Gampaha occupied households:  {int(house['households'].sum()):,}")
    say()

    say("=== Duplicate keys (should all be 0) ===")
    for name, df in [("boundaries", bnd), ("population", pop), ("housing", house)]:
        d = df[df["admin_code"].duplicated(keep=False)]
        say(f"{name}: {len(d)} rows share a key")
        for _, r in d.iterrows():
            nm = r.get("gnd_name", r.get("gn_name"))
            say(f"    {r['admin_code']}  {nm}")
    say()

    b_keys = set(bnd["admin_code"].dropna().astype(int))
    p_keys = set(pop["admin_code"])
    h_keys = set(house["admin_code"])

    say("=== Matching ===")
    say(f"Boundaries with population:   {len(b_keys & p_keys)} of {len(b_keys)}")
    say(f"Boundaries with households:   {len(b_keys & h_keys)} of {len(b_keys)}")
    say(f"Population rows = housing rows (same keys): {p_keys == h_keys}")
    say()

    say("=== On the map but NOT in the census ===")
    miss = bnd[~bnd["admin_code"].isin(p_keys)]
    if miss.empty:
        say("    none")
    for _, r in miss.iterrows():
        say(f"    {r['admin_code']}  GN {r.get('gnd_no')}  {r.get('gnd_name')}  (DS {r.get('dsd_name')})")
    say()

    say("=== In the census but NOT on the map ===")
    extra = pop[~pop["admin_code"].isin(b_keys)]
    if extra.empty:
        say("    none")
    for _, r in extra.iterrows():
        say(f"    {r['admin_code']}  GN {r['gn_number']}  {r['gn_name']}  (DS {r['ds_name']})  pop {r['pop_total']}")
    say()

    # Name check on matched rows: catches a key that matches but points to a different place.
    m = bnd[["admin_code", "gnd_name"]].merge(pop[["admin_code", "gn_name"]], on="admin_code")
    norm = lambda s: str(s).lower().replace(" ", "").replace("-", "").replace(".", "")
    diff = m[m["gnd_name"].map(norm) != m["gn_name"].map(norm)]
    say(f"=== Matched keys whose names differ: {len(diff)} (spelling differences are normal; check any that look like different places) ===")
    for _, r in diff.head(40).iterrows():
        say(f"    {r['admin_code']}  map: {r['gnd_name']}  |  census: {r['gn_name']}")
    if len(diff) > 40:
        say(f"    ... and {len(diff) - 40} more (all listed in join_report.txt)")
        for _, r in diff.iloc[40:].iterrows():
            report.append(f"    {r['admin_code']}  map: {r['gnd_name']}  |  census: {r['gn_name']}")
    say()

    # Joined table
    keep_pop = ["admin_code", "ds_name", "gn_name", "gn_number", "pop_total", "pop_male",
                "pop_female", "age_0_14", "age_15_59", "age_60_64", "age_65_plus"]
    census = pop[keep_pop].merge(house[["admin_code", "households"]], on="admin_code", how="outer")
    table = bnd[["admin_code", "gnd_name", "gnd_no", "dsd_name"]].merge(census, on="admin_code", how="left")
    table.to_csv(out / "gn_gampaha_census.csv", index=False)

    lookup = census.set_index("admin_code").to_dict("index")
    for f in gj["features"]:
        k = f["properties"].get("admin_code")
        row = lookup.get(int(k)) if k is not None else None
        for c in ["pop_total", "pop_male", "pop_female", "age_0_14", "age_15_59",
                  "age_60_64", "age_65_plus", "households"]:
            v = row.get(c) if row else None
            f["properties"][c] = None if v is None or pd.isna(v) else int(v)
    json.dump(gj, open(out / "gn_gampaha_census.geojson", "w", encoding="utf-8"), ensure_ascii=False)

    say("=== Written ===")
    say(f"    {out / 'gn_gampaha_census.csv'}")
    say(f"    {out / 'gn_gampaha_census.geojson'}")
    say(f"    {out / 'join_report.txt'}")
    (out / "join_report.txt").write_text("\n".join(report), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
