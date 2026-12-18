-- CascadeRisk-SL shared database: C3 tables (owner: C3)
-- Geometry stored in EPSG:4326; transform to EPSG:5235 for areas and distances.

-- C3 static: GN divisions with Census 2024 (provisional) population and households
CREATE TABLE IF NOT EXISTS gn_divisions (
    admin_code  INTEGER PRIMARY KEY,          -- district + DS (2) + GN (3), e.g. 1209490; 0 = Negombo lagoon
    gn_no       TEXT,
    gn_name     TEXT,
    ds_name     TEXT,
    population  INTEGER,
    households  INTEGER,
    area_km2    REAL,
    is_water    BOOLEAN NOT NULL DEFAULT FALSE,
    geom        GEOMETRY(MultiPolygon, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS gn_divisions_geom_idx ON gn_divisions USING GIST (geom);

-- C3 per forecast run: flood zones
CREATE TABLE IF NOT EXISTS flood_zones (
    zone_id     SERIAL PRIMARY KEY,
    issued_at   TIMESTAMP NOT NULL,           -- Sri Lanka time, same as the risk_forecast run
    basin       TEXT,
    risk_level  TEXT NOT NULL CHECK (risk_level IN ('Low','Medium','High')),
    method      TEXT NOT NULL,                -- e.g. 'irrigation_map', 'dem_rule'
    geom        GEOMETRY(MultiPolygon, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS flood_zones_geom_idx ON flood_zones USING GIST (geom);
CREATE INDEX IF NOT EXISTS flood_zones_issued_idx ON flood_zones (issued_at);

-- C3 per forecast run: who and what is exposed, per GN division
CREATE TABLE IF NOT EXISTS exposure_gn (
    admin_code   INTEGER NOT NULL REFERENCES gn_divisions(admin_code),
    issued_at    TIMESTAMP NOT NULL,
    flooded_km2  REAL,
    people       INTEGER,                     -- estimated (area-weighted)
    households   INTEGER,                     -- estimated (area-weighted)
    schools      INTEGER,
    hospitals    INTEGER,
    PRIMARY KEY (admin_code, issued_at)
);
