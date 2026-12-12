-- CascadeRisk-SL shared database: C1 tables (owner: C1)
-- Rules for ALL components: one station_id per station; times in Sri Lanka time
-- (UTC+05:30); geometry in EPSG:4326; metres, mm, km2, seconds.

CREATE EXTENSION IF NOT EXISTS postgis;

CREATE TABLE IF NOT EXISTS stations (
    station_id  SERIAL PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    basin       TEXT,
    district    TEXT,
    alert_m     REAL,               -- latest known thresholds, in metres
    minor_m     REAL,
    major_m     REAL,
    usable      BOOLEAN NOT NULL DEFAULT TRUE,   -- FALSE for Ampara, Thambuththegama
    geom        GEOMETRY(Point, 4326) NOT NULL
);

-- C1 hourly collector: one row per station per reading time

CREATE TABLE IF NOT EXISTS gauge_obs (
    station_id     INTEGER NOT NULL REFERENCES stations(station_id),
    obs_time       TIMESTAMP NOT NULL,            -- Sri Lanka time
    water_level_m  REAL,
    rainfall_mm    REAL,
    flood_status   TEXT CHECK (flood_status IN ('normal','alert','minor','major')),
    quality_flag   TEXT CHECK (quality_flag IN ('suspect','impossible')),  -- NULL = OK
    alert_m        REAL,                          -- thresholds recorded with the reading
    minor_m        REAL,
    major_m        REAL,
    source         TEXT NOT NULL,                 -- gauges_history / gauges_live / dmc_bulletin
    loaded_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (station_id, obs_time)
);
CREATE INDEX IF NOT EXISTS gauge_obs_time_idx ON gauge_obs (obs_time);