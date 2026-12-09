# C2 dataset 2: satellite rainfall (NASA IMERG V07), Sri Lanka, daily

Built 6 Dec 2026 from 3,260 files downloaded by Lokitha with `download_imerg.py`.

## Files

| File | What it is |
|---|---|
| `imerg_daily_srilanka_grid.nc` | The full grid: 3,260 days × 41 × 25 cells (0.1°, about 11 km), mm/day. Has a `run` column: F = Final, L = Late |
| `imerg_daily_by_station.csv` | One row per station per day for all 42 gauge stations. `imerg_cell_mm` is the cell the station sits in; `imerg_3x3_mm` is the mean of the 3 × 3 cells around it (about 30 km), which is smoother and slightly better |
| `imerg_daily_by_basin.csv` | One column per named river basin (102 of them): the mean rainfall over the basin's cells |
| `basin_cells.csv` | How many grid cells each basin used. For 25 small basins no cell centre falls inside, so they use the nearest cell |
| `imerg_daily_srilanka.csv` | Island-wide daily mean and the wettest cell, plus `run` |
| `merge_log.txt` | Merge checks |
| `merge_imerg.py`, `download_imerg.py` | Scripts to rebuild or extend these files |

## Coverage

- **2018-01-01 → 2025-09-30: IMERG Final** (GPM_3IMERGDF v07; gauge-corrected, best quality). 2,830 days.
- **2025-10-01 → 2026-12-04: IMERG Late** (GPM_3IMERGDL v07; about 14 h behind real time, no gauge correction). 430 days. This includes Cyclone Ditwah.
- No missing days, no duplicate days, no empty or negative values.
- The Final V07 record ends on 30 Sep 2025 because NASA is moving to V08. When V08 Final is public, re-download and replace both parts with V08 so the record is one consistent version.

## Important: what "a day" means
Each IMERG day is a **UTC day**: 00:00–23:59 UTC = **05:30 to 05:29 the next day, Sri Lanka time**. When you join this to gauge readings, shift the gauge times by −5:30 before taking the date, or use the `utc_day` approach in the check below.

## Checks

**Cyclone Ditwah (Late run).** Island-mean rainfall was 31–37 mm/day on 24–25 Nov 2025 and peaked at **86 mm/day on 26 Nov and 77 mm/day on 27 Nov**. Those are the two wettest days in the whole 2018–2026 record. The wettest cell reached 216 mm on 27 Nov. Rain stopped on 29 Nov. The gauges peaked on 27–30 Nov, which is the expected 1–3 day lag behind the rain: a useful lag feature for the model.

**Against the stations' own rain gauges** (Feb–Dec 2026; hourly readings summed per UTC day; days with at least 20 hourly readings; 10,097 station-days at 37 stations):

| | Daily | Weekly |
|---|---|---|
| Correlation with `imerg_3x3_mm` | 0.66 | 0.78 |
| Mean rain, gauge vs IMERG | 8.9 vs 7.8 mm/day | |

- Of the 425 days when a gauge recorded at least 50 mm, IMERG showed at least 20 mm on 304 (72%). Satellites smooth out very local downpours, so IMERG under-reads the biggest single-gauge days.
- Agreement by station: best at Baddegama (0.77), Badalgama and Ellagawa. Weakest at Kuda Oya (0.47).
- **Nagalagam Street's rain gauge is broken.** It reads 0 mm almost every day, including all 12 days when IMERG had more than 20 mm. Use IMERG for rainfall there, and tell C1 so the station's `rainfall_mm` gets flagged.

**Late vs Final.** The mean daily island rainfall in the Late period (Jan–Sep 2026: 4.2 mm; Oct–Dec 2025: 9.8 mm) sits within the range of the Final years (3.1–4.3 and 7.0–13.5). No obvious jump at the switch, but cross-check with CHIRPS (dataset 3) to be sure.

## Suggested features for C2
For each station, from `imerg_3x3_mm` and its basin's column: rain today, totals over the previous 1, 3, 7 and 14 days, and the maximum over the previous 3 days. The basin columns capture rain falling upstream, which reaches the gauge later.

## Keeping it current
Next time, download Late links from **2026-12-05** onwards, run `download_imerg.py` into `imerg/late`, then run `merge_imerg.py` again. For live forecasts use IMERG **Early** (GPM_3IMERGDE daily or GPM_3IMERGHHE half-hourly), which is about 4 h behind real time.
