"""Merge IMERG daily subset files (Final + Late) into one cube, then station and basin daily series.
Usage: python merge_imerg.py <imerg_dir> <gis_dir> <out_dir>
"""
import glob, json, os, re, sys
import numpy as np, pandas as pd, xarray as xr
from shapely.geometry import shape, Point
from shapely.ops import unary_union
from shapely.prepared import prep

src, gis, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
log = []

files = sorted(glob.glob(os.path.join(src, "*", "IMERG_*.nc4")))
parts, bad = [], []
ref = None
for f in files:
    run = re.search(r"IMERG_([FL])_", f).group(1)
    try:
        d = xr.open_dataset(f)[["precipitation"]].load()
    except Exception as e:
        bad.append((f, str(e))); continue
    if ref is None:
        ref = (d.lon.values.copy(), d.lat.values.copy())
    elif not (np.allclose(d.lon, ref[0]) and np.allclose(d.lat, ref[1])):
        bad.append((f, "grid differs")); continue
    d = d.assign_coords(run=("time", [run]))
    parts.append(d)
cube = xr.concat(parts, "time").sortby("time")
cube["precipitation"] = cube.precipitation.transpose("time", "lat", "lon")
t = pd.DatetimeIndex(cube.time.values)
full = pd.date_range(t.min(), t.max(), freq="D")
p = cube.precipitation
log += [f"files: {len(files)} read, {len(bad)} bad {bad[:3]}",
        f"days: {len(t)} ({t.min().date()} to {t.max().date()}), duplicates {t.duplicated().sum()}, "
        f"missing days {len(full.difference(t))}",
        f"runs: Final {int((cube.run=='F').sum())}, Late {int((cube.run=='L').sum())}",
        f"grid: {p.sizes['lat']} lat x {p.sizes['lon']} lon, lat {float(p.lat.min()):.2f}-{float(p.lat.max()):.2f}, "
        f"lon {float(p.lon.min()):.2f}-{float(p.lon.max()):.2f}",
        f"values: empty cells {int(p.isnull().sum())}, negative {int((p < 0).sum())}, "
        f"max {float(p.max()):.1f} mm/day on {pd.Timestamp(p.max('lat').max('lon').idxmax('time').values).date()}"]

cube.attrs = {"title": "IMERG V07 daily precipitation, Sri Lanka subset",
              "source": "NASA GES DISC GPM_3IMERGDF.07 (Final, to 2025-09-30) + GPM_3IMERGDL.07 (Late, from 2025-10-01)",
              "units": "mm/day", "day": "UTC day 00:00-23:59 (= 05:30-05:29 Sri Lanka time next day)"}
cube.to_netcdf(os.path.join(out, "imerg_daily_srilanka_grid.nc"),
               encoding={"precipitation": {"zlib": True, "complevel": 4}})

# ---- land mask (cell centre inside Sri Lanka districts)
dist = json.load(open(os.path.join(gis, "lka_adm2.geojson")))
land = prep(unary_union([shape(f["geometry"]) for f in dist["features"]]))
LON, LAT = np.meshgrid(p.lon.values, p.lat.values)
mask = np.array([[land.contains(Point(x, y)) for x, y in zip(rx, ry)] for rx, ry in zip(LON, LAT)])
log.append(f"land cells: {mask.sum()} of {mask.size}")

daily = pd.DataFrame(index=t)
daily.index.name = "date"
daily["run"] = cube.run.values
daily["srilanka_mean_mm"] = p.where(mask).mean(("lat", "lon")).values.round(2)
daily["srilanka_max_cell_mm"] = p.where(mask).max(("lat", "lon")).values.round(2)

# ---- stations: nearest cell + 3x3 mean (about 30 km box)
st = pd.read_csv(os.path.join(gis, "stations.csv"))
lat_c = [c for c in st.columns if c.lower() in ("latitude", "lat")][0]
lon_c = [c for c in st.columns if c.lower() in ("longitude", "lon")][0]
name_c = [c for c in st.columns if c.lower() in ("station", "name", "gauge")][0]
rows = []
for _, s in st.iterrows():
    i = int(np.abs(p.lat.values - s[lat_c]).argmin()); j = int(np.abs(p.lon.values - s[lon_c]).argmin())
    cell = p.isel(lat=i, lon=j).values
    box = p.isel(lat=slice(max(i - 1, 0), i + 2), lon=slice(max(j - 1, 0), j + 2)).mean(("lat", "lon")).values
    rows.append(pd.DataFrame({"date": t, "station": s[name_c], "imerg_cell_mm": cell.round(2),
                              "imerg_3x3_mm": box.round(2), "run": cube.run.values}))
stdf = pd.concat(rows)
stdf.to_csv(os.path.join(out, "imerg_daily_by_station.csv"), index=False)
log.append(f"stations: {st[name_c].nunique()} series")

# ---- basins: mean of land cells whose centre is inside the dissolved basin (by name)
bas = json.load(open(os.path.join(gis, "river_basins.geojson")))
byname = {}
for f in bas["features"]:
    n = (f["properties"].get("basin_name") or "Unnamed").strip()
    if f["properties"].get("named") is False:
        continue
    if n.lower() in ("unnamed", "placemark"):
        continue
    byname.setdefault(n, []).append(shape(f["geometry"]))
brows, bmeta = [], []
for n, geoms in byname.items():
    g = unary_union(geoms); pg = prep(g)
    m = np.array([[pg.contains(Point(x, y)) for x in p.lon.values] for y in p.lat.values])
    how = "cells inside"
    if not m.any():                                      # small basin: nearest cell to centroid
        c = g.representative_point()
        m = np.zeros_like(m); m[np.abs(p.lat.values - c.y).argmin(), np.abs(p.lon.values - c.x).argmin()] = True
        how = "nearest cell"
    bmeta.append({"basin": n, "cells": int(m.sum()), "method": how})
    brows.append(pd.Series(p.where(m).mean(("lat", "lon")).values.round(2), index=t, name=n))
bdf = pd.concat(brows, axis=1); bdf.index.name = "date"
bdf.to_csv(os.path.join(out, "imerg_daily_by_basin.csv"))
pd.DataFrame(bmeta).to_csv(os.path.join(out, "basin_cells.csv"), index=False)
daily.to_csv(os.path.join(out, "imerg_daily_srilanka.csv"))
log.append(f"basins: {len(bmeta)} named basins, {sum(b['method']=='nearest cell' for b in bmeta)} used nearest cell")
open(os.path.join(out, "merge_log.txt"), "w").write("\n".join(log) + "\n")
print("\n".join(log))
