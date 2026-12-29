-- CascadeRisk-SL shared database: C4 tables (owner: C4)
-- Geometry stored in EPSG:4326; transform to EPSG:5235 for distances.

-- C4 static: hospitals (and other health facilities) in Gampaha
CREATE TABLE IF NOT EXISTS facilities (
    facility_id      SERIAL PRIMARY KEY,
    osm_id           BIGINT UNIQUE,                 -- NULL for facilities added by hand
    name             TEXT NOT NULL UNIQUE,
    type             TEXT,                          -- facility_type: general / divisional / specialised / ...
    ownership        TEXT,                          -- government / private
    use_for_routing  BOOLEAN NOT NULL DEFAULT TRUE, -- admits emergency patients
    road_node        BIGINT,                        -- nearest node in the road graph
    road_snap_m      REAL,                          -- distance from the hospital to that node
    geom             GEOMETRY(Point, 4326) NOT NULL
);
CREATE INDEX IF NOT EXISTS facilities_geom_idx ON facilities USING GIST (geom);

-- C4 static: drivable road network of Gampaha (from the OSMnx graph)
CREATE TABLE IF NOT EXISTS road_edges (
    u              BIGINT NOT NULL,                 -- start node
    v              BIGINT NOT NULL,                 -- end node
    key            INTEGER NOT NULL DEFAULT 0,
    name           TEXT,
    highway        TEXT,                            -- road type
    length_m       REAL,
    speed_kph      REAL,
    travel_time_s  REAL,
    geom           GEOMETRY(LineString, 4326),
    PRIMARY KEY (u, v, key)
);
CREATE INDEX IF NOT EXISTS road_edges_geom_idx ON road_edges USING GIST (geom);
