"""Merge downloaded CHIRPS v3 daily Sri Lanka windows into a grid, station and basin tables
(same layout as the IMERG outputs). Usage: python merge_chirps.py <chirps_dir> <gis_dir> <out_dir>
"""
import glob, json, os, sys
import numpy as np, pandas as pd, xarray as xr
from shapely.geometry import shape, Point
from shapely.ops import unary_union
from shapely.prepared import prep

src, gis, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
w, s, e, n = json.load(open(os.path.join(src, "grid.json")))["bounds_west_south_east_north"]
files = sorted(glob.glob(os.path.join(src, "days", "*.npy")))
dates = pd.to_datetime([os.path.basename(f)[:8] for f in files])
prods = [os.path.basename(f)[9:-4] for f in files]
arr = np.stack([np.load(f) for f in files])               # (time, rows top->bottom, cols)
ny, nx = arr.shape[1:]
res_y, res_x = (n - s) / ny, (e - w) / nx
lat = n - res_y * (np.arange(ny) + 0.5)
lon = w + res_x * (np.arange(nx) + 0.5)
arr, lat = arr[:, ::-1, :], lat[::-1]                       # south -> north
da = xr.DataArray(arr, coords={"time": dates, "lat": lat.round(4), "lon": lon.round(4)},
                  dims=("time", "lat", "lon"), name="precipitation", attrs={"units": "mm/day"})
cube = da.to_dataset()
cube = cube.assign_coords(product=("time", prods))
cube.attrs = {"title": "CHIRPS v3.0 daily precipitation, Sri Lanka subset",
              "source": "UCSB Climate Hazards Center. final/rnl (ERA5 daily timing) to 2026-10-31; prelim/sat after",
              "units": "mm/day", "day": "UTC calendar day used for disaggregation (see CHIRPS readme)",
              "citation": "Funk et al., CHIRPS v3 (Climate Hazards Center, UCSB)"}
cube.to_netcdf(os.path.join(out, "chirps_daily_srilanka_grid.nc"),
               encoding={"precipitation": {"zlib": True, "complevel": 4}})
p = cube.precipitation
t = pd.DatetimeIndex(dates)
full = pd.date_range(t.min(), t.max())
log = [f"days: {len(t)} ({t.min().date()} to {t.max().date()}), missing {len(full.difference(t))}, dup {t.duplicated().sum()}",
       f"products: final_rnl {prods.count('final_rnl')}, prelim_sat {prods.count('prelim_sat')}",
       f"grid: {ny} x {nx} at 0.05 deg, lat {lat.min():.3f}-{lat.max():.3f}, lon {lon.min():.3f}-{lon.max():.3f}",
       f"values: NaN cells per day (ocean) {int(np.isnan(arr[0]).sum())}, negative {int((arr < 0).sum())}, "
       f"max {np.nanmax(arr):.1f} mm/day"]

dist = json.load(open(os.path.join(gis, "lka_adm2.geojson")))
land = prep(unary_union([shape(f["geometry"]) for f in dist["features"]]))
mask = np.array([[land.contains(Point(x, y)) for x in lon] for y in lat])
log.append(f"land cells: {mask.sum()}")
daily = pd.DataFrame({"product": prods,
                      "srilanka_mean_mm": p.where(mask).mean(("lat", "lon")).values.round(2),
                      "srilanka_max_cell_mm": p.where(mask).max(("lat", "lon")).values.round(2)}, index=t)
daily.index.name = "date"
daily.to_csv(os.path.join(out, "chirps_daily_srilanka.csv"))

st = pd.read_csv(os.path.join(gis, "stations.csv"))
rows = []
for _, r in st.iterrows():
    i = int(np.abs(lat - r.latitude).argmin()); j = int(np.abs(lon - r.longitude).argmin())
    cell = p.isel(lat=i, lon=j).values
    # 5x5 cells of 0.05 deg = about the same 0.25 deg (~28 km) box as IMERG's 3x3 at 0.1 deg... use 6x6 ~ 0.3 deg
    box = p.isel(lat=slice(max(i - 3, 0), i + 3), lon=slice(max(j - 3, 0), j + 3)).mean(("lat", "lon")).values
    rows.append(pd.DataFrame({"date": t, "station": r.station, "chirps_cell_mm": np.round(cell, 2),
                              "chirps_box_mm": np.round(box, 2), "product": prods}))
pd.concat(rows).to_csv(os.path.join(out, "chirps_daily_by_station.csv"), index=False)
log.append(f"stations: {len(st)}")

bas = json.load(open(os.path.join(gis, "river_basins.geojson")))
byname = {}
for f in bas["features"]:
    pr = f["properties"]
    if pr.get("named") is False or not pr.get("basin_name"):
        continue
    byname.setdefault(pr["basin_name"].strip(), []).append(shape(f["geometry"]))
cols, meta = [], []
for nm, geoms in byname.items():
    g = unary_union(geoms); pg = prep(g)
    m = np.array([[pg.contains(Point(x, y)) for x in lon] for y in lat]) & ~np.isnan(arr[0])
    how = "cells inside"
    if not m.any():
        c = g.representative_point(); m = np.zeros_like(m)
        m[np.abs(lat - c.y).argmin(), np.abs(lon - c.x).argmin()] = True; how = "nearest cell"
    meta.append({"basin": nm, "cells": int(m.sum()), "method": how})
    cols.append(pd.Series(p.where(m).mean(("lat", "lon")).values.round(2), index=t, name=nm))
b = pd.concat(cols, axis=1); b.index.name = "date"
b.to_csv(os.path.join(out, "chirps_daily_by_basin.csv"))
pd.DataFrame(meta).to_csv(os.path.join(out, "basin_cells.csv"), index=False)
log.append(f"basins: {len(meta)}, nearest-cell {sum(m['method'] == 'nearest cell' for m in meta)}")
open(os.path.join(out, "merge_log.txt"), "w").write("\n".join(log) + "\n")
print("\n".join(log))
