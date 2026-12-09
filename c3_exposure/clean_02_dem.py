"""
C3 cleaning step 2: elevation (Copernicus GLO-30 DEM).

Input : DEM_FOLDER/*.tif                     the 4 Copernicus tiles (N06/N07 x E079/E080)
        PROCESSED/c3_gampaha_boundary.gpkg   Gampaha outline from clean_01_gn_census.py
Output: PROCESSED/c3_dem_gampaha_30m.tif     merged, reprojected to EPSG:5235 (30 m), clipped to Gampaha
        PROCESSED/clean_02_report.txt

Usage (inside c3env):
    python clean_02_dem.py DEM_FOLDER PROCESSED_FOLDER
"""
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.mask import mask
from rasterio.merge import merge
from rasterio.warp import Resampling, calculate_default_transform, reproject

CRS_OUT = "EPSG:5235"
RES = 30  # metres
NODATA = -9999.0
BUFFER_M = 500  # keep a 500 m margin around Gampaha so edge GNs get full coverage


def main(dem_dir, proc):
    dem_dir, proc = Path(dem_dir), Path(proc)
    lines = []

    def say(s=""):
        print(s)
        lines.append(s)

    tiles = sorted(dem_dir.glob("*.tif"))
    say(f"Tiles found: {len(tiles)}")
    for t in tiles:
        with rasterio.open(t) as src:
            say(f"    {t.name}  {src.width}x{src.height}  {src.crs}  nodata={src.nodata}")
    if len(tiles) != 4:
        say("WARNING: expected 4 tiles (N06_E079, N06_E080, N07_E079, N07_E080)")

    # 1. Merge the tiles
    srcs = [rasterio.open(t) for t in tiles]
    merged, m_transform = merge(srcs, nodata=NODATA)
    m_crs = srcs[0].crs
    for s in srcs:
        s.close()
    merged = merged.astype("float32")

    # 2. Outline (buffered) in the DEM's CRS for a first rough crop
    outline = gpd.read_file(proc / "c3_gampaha_boundary.gpkg").to_crs(CRS_OUT)
    outline_buf = outline.buffer(BUFFER_M)

    profile = {"driver": "GTiff", "dtype": "float32", "count": 1, "nodata": NODATA,
               "crs": m_crs, "transform": m_transform,
               "height": merged.shape[1], "width": merged.shape[2]}
    with MemoryFile() as mf:
        with mf.open(**profile) as ds:
            ds.write(merged)
        with mf.open() as ds:
            rough, r_transform = mask(ds, outline.buffer(3000).to_crs(m_crs), crop=True, all_touched=True, nodata=NODATA, filled=True)

    # 3. Reproject to Sri Lanka Grid 1999, 30 m, bilinear
    h, w = rough.shape[1], rough.shape[2]
    left, top = r_transform.c, r_transform.f
    right, bottom = left + r_transform.a * w, top + r_transform.e * h
    dst_transform, dw, dh = calculate_default_transform(m_crs, CRS_OUT, w, h, left, bottom, right, top, resolution=RES)
    out = np.full((1, dh, dw), NODATA, dtype="float32")
    reproject(rough, out, src_transform=r_transform, src_crs=m_crs, src_nodata=NODATA,
              dst_transform=dst_transform, dst_crs=CRS_OUT, dst_nodata=NODATA,
              resampling=Resampling.bilinear)

    # 4. Final clip to the buffered outline in EPSG:5235
    prof2 = {"driver": "GTiff", "dtype": "float32", "count": 1, "nodata": NODATA,
             "crs": CRS_OUT, "transform": dst_transform, "height": dh, "width": dw}
    with MemoryFile() as mf:
        with mf.open(**prof2) as ds:
            ds.write(out)
        with mf.open() as ds:
            final, f_transform = mask(ds, outline_buf, crop=True, nodata=NODATA, filled=True)

    # 5. Checks: holes inside Gampaha (not the margin)
    prof3 = dict(prof2, height=final.shape[1], width=final.shape[2], transform=f_transform,
                 compress="deflate", tiled=True, blockxsize=256, blockysize=256)
    in_district = geometry_mask(outline.geometry, final.shape[1:], f_transform, invert=True)
    vals = final[0][in_district]
    holes = int(np.sum(vals == NODATA))
    good = vals[vals != NODATA]

    say()
    say(f"Output grid:      {final.shape[2]} x {final.shape[1]} pixels, {RES} m, {CRS_OUT}")
    say(f"Pixels in Gampaha: {in_district.sum():,}")
    say(f"Missing-value holes inside Gampaha: {holes} ({100 * holes / max(1, in_district.sum()):.3f}%)")
    say(f"Elevation in Gampaha: min {good.min():.1f} m, max {good.max():.1f} m, mean {good.mean():.1f} m")
    say(f"Share of Gampaha below 5 m:  {100 * np.mean(good < 5):.1f}%")
    say(f"Share of Gampaha below 10 m: {100 * np.mean(good < 10):.1f}%")
    neg = int(np.sum(good < 0))
    say(f"Pixels below 0 m (sea/lagoon or DSM noise): {neg}")

    out_path = proc / "c3_dem_gampaha_30m.tif"
    with rasterio.open(out_path, "w", **prof3) as dst:
        dst.write(final)
        dst.set_band_description(1, "Elevation (m), Copernicus GLO-30 DSM, EPSG:5235")
    say()
    say("Written:")
    say(f"    {out_path}")
    say(f"    {proc / 'clean_02_report.txt'}")
    say()
    say("Note: Copernicus GLO-30 is a surface model (DSM): buildings and trees raise heights in towns.")
    (proc / "clean_02_report.txt").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
