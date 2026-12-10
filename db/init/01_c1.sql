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