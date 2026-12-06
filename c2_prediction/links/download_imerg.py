"""
Download IMERG files from GES DISC link lists (Final + Late), Sri Lanka subset.

Before running:
  1. pip install requests
  2. Earthdata profile -> "Generate Token" -> copy it.
  3. Set it for this terminal only (never paste it into code or Git):
       Git Bash / Mac / Linux:  export EARTHDATA_TOKEN="paste-token-here"
       Windows PowerShell:      $env:EARTHDATA_TOKEN="paste-token-here"

Run (from the folder with the two link files):
  python download_imerg.py final_links.txt imerg/final
  python download_imerg.py late_links.txt  imerg/late

Files are saved as IMERG_<run>_YYYYMMDD.nc4. Re-running skips files already downloaded,
so if it stops halfway just run it again.
"""
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

WORKERS = 4      # be polite to NASA's servers
RETRIES = 4


def target_name(url):
    run = "F" if "IMERGDF" in url else "L" if "IMERGDL" in url else "E"
    day = re.search(r"3IMERG\.(\d{8})", url).group(1)
    return f"IMERG_{run}_{day}.nc4"


def fetch(session, url, path):
    if os.path.exists(path) and os.path.getsize(path) > 1000:
        return "skip"
    for attempt in range(1, RETRIES + 1):
        try:
            r = session.get(url, timeout=120)
            if r.status_code == 401:
                raise SystemExit("401 Unauthorized: token wrong/expired, or NASA GESDISC DATA ARCHIVE "
                                 "not approved in your Earthdata profile.")
            r.raise_for_status()
            data = r.content
            if not data.startswith(b"\x89HDF"):          # netCDF-4 files start with the HDF5 signature
                raise ValueError(f"not a netCDF file (got {data[:60]!r})")
            tmp = path + ".part"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
            return "ok"
        except SystemExit:
            raise
        except Exception as err:
            if attempt == RETRIES:
                return f"FAILED: {err}"
            time.sleep(5 * attempt)


def main():
    links_file, out_dir = sys.argv[1], sys.argv[2]
    token = os.environ.get("EARTHDATA_TOKEN")
    if not token:
        raise SystemExit("Set EARTHDATA_TOKEN first (see the top of this file).")
    os.makedirs(out_dir, exist_ok=True)
    urls = [l.strip() for l in open(links_file) if l.strip().startswith("http")]
    print(f"{len(urls)} links -> {out_dir}")

    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {token}"
    done = failed = skipped = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {pool.submit(fetch, s, u, os.path.join(out_dir, target_name(u))): u for u in urls}
        for i, job in enumerate(as_completed(jobs), 1):
            res = job.result()
            if res == "ok":
                done += 1
            elif res == "skip":
                skipped += 1
            else:
                failed += 1
                with open(os.path.join(out_dir, "failed_links.txt"), "a") as f:
                    f.write(jobs[job] + "\n")
                print(f"  {target_name(jobs[job])}: {res}")
            if i % 100 == 0 or i == len(urls):
                print(f"  {i}/{len(urls)}  new {done}, already had {skipped}, failed {failed}")
    print("Done." if not failed else f"{failed} failed - just run the same command again.")


if __name__ == "__main__":
    main()
