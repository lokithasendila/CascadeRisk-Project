-- CascadeRisk-SL shared database: C2 tables (owner: C2)
-- Needs 01_c1.sql first (risk_forecast links to stations).

-- C2 daily rainfall: one row per station or basin per day
CREATE TABLE IF NOT EXISTS rain_daily (
    area_type      TEXT NOT NULL CHECK (area_type IN ('station','basin')),
    area_id        TEXT NOT NULL,          -- station_id (as text) or basin name
    day            DATE NOT NULL,          -- IMERG/CHIRPS day = UTC day (05:30 to 05:29 Sri Lanka time)
    imerg_mm       REAL,                   -- station: grid cell over the station; basin: basin mean
    imerg_box_mm   REAL,                   -- station only: mean of the ~30 km box around it
    chirps_mm      REAL,
    chirps_box_mm  REAL,
    imerg_run      TEXT,                   -- 'final' or 'late'
    chirps_product TEXT,                   -- 'final' or 'prelim'
    PRIMARY KEY (area_type, area_id, day)
);
CREATE INDEX IF NOT EXISTS rain_daily_day_idx ON rain_daily (day);

-- C2 forecasts: one row per station per forecast run
CREATE TABLE IF NOT EXISTS risk_forecast (
    forecast_id      SERIAL PRIMARY KEY,
    station_id       INTEGER NOT NULL REFERENCES stations(station_id),
    issued_at        TIMESTAMP NOT NULL,                  -- Sri Lanka time
    valid_until      TIMESTAMP NOT NULL,
    probability      REAL NOT NULL CHECK (probability BETWEEN 0 AND 1),
    risk_level       TEXT NOT NULL CHECK (risk_level IN ('Low','Medium','High')),
    expected_status  TEXT CHECK (expected_status IN ('normal','alert','minor','major')),
    drivers          JSONB,                               -- e.g. {"rain_3d_mm": 120, "rise_m_per_day": 0.8}
    model_version    TEXT NOT NULL,
    UNIQUE (station_id, issued_at, model_version)
);
CREATE INDEX IF NOT EXISTS risk_forecast_issued_idx ON risk_forecast (issued_at);
