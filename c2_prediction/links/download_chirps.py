"""Download CHIRPS v3 daily rainfall for Sri Lanka by reading only the Sri Lanka window of each global file.
No account needed. Usage: python download_chirps.py <out_dir> [start YYYY-MM-DD] [end YYYY-MM-DD]

final (rnl = ERA5 daily timing):  .../daily/final/rnl/cogs/<year>/chirps-v3.0.rnl.<Y>.<m>.<d>.cog
prelim (only 'sat' = IMERG timing): .../daily/prelim/sat/<year>/chirps-v3.0.prelim.<Y>.<m>.<d>.tif
Writes one small .npy per day plus grid.json, then skip-on-rerun.
"""
import json, os, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".cog,.tif")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "4")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "3")
import numpy as np, pandas as pd, rasterio, requests
from rasterio.windows import from_bounds

BASE = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily"
BBOX = (79.5, 5.9, 81.9, 9.9)          # west, south, east, north (same as IMERG)


def listing(url, ext):
    r = requests.get(url, timeout=60)
    if r.status_code != 200:
        return set()
    import re
    return set(re.findall(r'href="([^"?/]+\.' + ext + ')"', r.text))


def plan(start, end):
    jobs = []
    for y in range(start.year, end.year + 1):
        fin = listing(f"{BASE}/final/rnl/cogs/{y}/", "cog")
        pre = listing(f"{BASE}/prelim/sat/{y}/", "tif")
        for d in pd.date_range(max(start, pd.Timestamp(y, 1, 1)), min(end, pd.Timestamp(y, 12, 31))):
            f = f"chirps-v3.0.rnl.{d:%Y.%m.%d}.cog"
            p = f"chirps-v3.0.prelim.{d:%Y.%m.%d}.tif"
            if f in fin:
                jobs.append((d, "final_rnl", f"{BASE}/final/rnl/cogs/{y}/{f}"))
            elif p in pre:
                jobs.append((d, "prelim_sat", f"{BASE}/prelim/sat/{y}/{p}"))
    return jobs


def read_one(url):
    with rasterio.open("/vsicurl/" + url) as s:
        w = from_bounds(*BBOX, s.transform).round_offsets().round_lengths()
        a = s.read(1, window=w).astype("float32")
        b = s.window_bounds(w)
    a[a < -1] = np.nan                    # nodata (-9999) -> NaN
    return a, b


def main():
    out = sys.argv[1]
    start = pd.Timestamp(sys.argv[2] if len(sys.argv) > 2 else "2018-01-01")
    end = pd.Timestamp(sys.argv[3] if len(sys.argv) > 3 else pd.Timestamp.today().normalize())
    os.makedirs(os.path.join(out, "days"), exist_ok=True)
    jobs = plan(start, end)
    print(f"{len(jobs)} days available ({sum(j[1]=='final_rnl' for j in jobs)} final_rnl, "
          f"{sum(j[1]=='prelim_sat' for j in jobs)} prelim_sat)", flush=True)
    meta_path = os.path.join(out, "days_index.csv")
    done = {}
    if os.path.exists(meta_path):
        done = pd.read_csv(meta_path).set_index("date")["product"].to_dict()

    def work(job):
        d, prod, url = job
        fn = os.path.join(out, "days", f"{d:%Y%m%d}_{prod}.npy")
        if os.path.exists(fn):
            return d, prod, None, "skip"
        for k in range(4):
            try:
                a, b = read_one(url)
                np.save(fn, a)
                return d, prod, b, "ok"
            except Exception as e:
                err = e; time.sleep(5 * (k + 1))
        return d, prod, None, f"FAILED {err}"

    rows, grid, fails = [], None, []
    with ThreadPoolExecutor(8) as ex:
        futs = [ex.submit(work, j) for j in jobs]
        for i, f in enumerate(as_completed(futs), 1):
            d, prod, b, res = f.result()
            if res.startswith("FAILED"):
                fails.append((str(d.date()), prod, res))
            else:
                rows.append({"date": d.date(), "product": prod})
                if b is not None and grid is None:
                    grid = b
            if i % 250 == 0 or i == len(jobs):
                print(f"  {i}/{len(jobs)}  failed {len(fails)}", flush=True)
    pd.DataFrame(rows).sort_values("date").to_csv(meta_path, index=False)
    if grid is not None:
        json.dump({"bounds_west_south_east_north": grid, "res_deg": 0.05}, open(os.path.join(out, "grid.json"), "w"))
    if fails:
        pd.DataFrame(fails, columns=["date", "product", "error"]).to_csv(os.path.join(out, "failed.csv"), index=False)
    print("done; failed:", len(fails))


if __name__ == "__main__":
    main()
