"""
Database helpers for the datasprint schema.

Handles connection, schema/table creation, profile upserts, and QGIS
project/relationship writes. All pipeline output goes to the datasprint
schema instead of CSV/JSON files.
"""

import psycopg2
import psycopg2.extras
import config
from utils import fix_surrogates

# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

_DDL = """
CREATE SCHEMA IF NOT EXISTS datasprint;

-- One row per shapefile (accessible or not)
CREATE TABLE IF NOT EXISTS datasprint.shp_profile (
    id                  SERIAL PRIMARY KEY,
    owner               TEXT,
    linux_path          TEXT NOT NULL UNIQUE,
    unc_path            TEXT,
    accessible          BOOLEAN NOT NULL DEFAULT FALSE,
    error               TEXT,
    filename            TEXT,
    geometry_type       TEXT,
    feature_count       INTEGER,
    epsg                INTEGER,
    crs_name            TEXT,
    crs_wkt             TEXT,
    crs_proj4           TEXT,
    extent_minx         DOUBLE PRECISION,
    extent_miny         DOUBLE PRECISION,
    extent_maxx         DOUBLE PRECISION,
    extent_maxy         DOUBLE PRECISION,
    field_count         INTEGER,
    schema_fingerprint  TEXT,
    inferred_themes     TEXT[],
    garbage_flags       TEXT[],
    profiled_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per attribute field per shapefile, including value samples
CREATE TABLE IF NOT EXISTS datasprint.shp_field (
    id               SERIAL PRIMARY KEY,
    profile_id       INTEGER NOT NULL
                         REFERENCES datasprint.shp_profile(id)
                         ON DELETE CASCADE,
    field_name       TEXT,
    field_type       TEXT,
    field_width      INTEGER,
    field_precision  INTEGER,
    distinct_count   INTEGER,
    scanned_features INTEGER,
    sample_values    TEXT[]
);

-- Sampled geometry hashes for duplicate detection
CREATE TABLE IF NOT EXISTS datasprint.shp_geom_hash (
    id          SERIAL PRIMARY KEY,
    profile_id  INTEGER NOT NULL
                    REFERENCES datasprint.shp_profile(id)
                    ON DELETE CASCADE,
    hash_value  TEXT NOT NULL
);

-- One row per QGIS project file
CREATE TABLE IF NOT EXISTS datasprint.qgis_project (
    id              SERIAL PRIMARY KEY,
    owner           TEXT,
    project_name    TEXT,
    project_path    TEXT NOT NULL UNIQUE,
    error           TEXT,
    parsed_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per layer per QGIS project
CREATE TABLE IF NOT EXISTS datasprint.qgis_layer (
    id                  SERIAL PRIMARY KEY,
    project_id          INTEGER NOT NULL
                            REFERENCES datasprint.qgis_project(id)
                            ON DELETE CASCADE,
    layer_name          TEXT,
    source              TEXT,
    normalised_source   TEXT,
    provider            TEXT,
    geometry_type       TEXT,
    layer_type          TEXT,
    group_name          TEXT,
    group_path          TEXT
);

-- Per-shapefile usage summary derived from all projects (rewritten each run)
CREATE TABLE IF NOT EXISTS datasprint.qgis_shapefile_usage (
    id              SERIAL PRIMARY KEY,
    shapefile       TEXT NOT NULL UNIQUE,
    user_count      INTEGER,
    project_count   INTEGER,
    users           TEXT[],
    projects        TEXT[]
);

-- Co-occurrence pairs (rewritten each run)
-- file_a is always lexicographically less than file_b
CREATE TABLE IF NOT EXISTS datasprint.qgis_co_occurrence (
    id                      SERIAL PRIMARY KEY,
    file_a                  TEXT NOT NULL,
    file_b                  TEXT NOT NULL,
    project_co_occurrence   INTEGER NOT NULL DEFAULT 0,
    group_co_occurrence     INTEGER NOT NULL DEFAULT 0,
    UNIQUE (file_a, file_b)
);
"""


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

def get_connection():
    """Return a new psycopg2 connection using settings from config."""
    return psycopg2.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        dbname=config.DB_NAME,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
    )


# ---------------------------------------------------------------------------
# Schema bootstrap
# ---------------------------------------------------------------------------

def ensure_schema(conn):
    """Create the datasprint schema and tables if they don't already exist."""
    with conn.cursor() as cur:
        cur.execute(_DDL)
    conn.commit()


# ---------------------------------------------------------------------------
# Profile upsert
# ---------------------------------------------------------------------------

def upsert_profile(conn, profile: dict) -> int:
    """
    Insert or update a shapefile profile and its child rows.

    Uses linux_path as the natural key so re-runs update rather than
    duplicate. Child rows (fields, geometry hashes) are deleted and
    re-inserted on each upsert so they always reflect the latest run.

    Returns the profile id.
    """
    path_tags = profile.get("path_tags", {})

    def _s(val):
        """Sanitize a string value, fixing surrogate-escaped bytes from OGR."""
        return fix_surrogates(val) if isinstance(val, str) else val

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO datasprint.shp_profile (
                owner, linux_path, unc_path, accessible, error,
                filename, geometry_type, feature_count,
                epsg, crs_name, crs_wkt, crs_proj4,
                extent_minx, extent_miny, extent_maxx, extent_maxy,
                field_count, schema_fingerprint,
                inferred_themes, garbage_flags, profiled_at
            ) VALUES (
                %(owner)s, %(linux_path)s, %(unc_path)s, %(accessible)s, %(error)s,
                %(filename)s, %(geometry_type)s, %(feature_count)s,
                %(epsg)s, %(crs_name)s, %(crs_wkt)s, %(crs_proj4)s,
                %(extent_minx)s, %(extent_miny)s, %(extent_maxx)s, %(extent_maxy)s,
                %(field_count)s, %(schema_fingerprint)s,
                %(inferred_themes)s, %(garbage_flags)s, now()
            )
            ON CONFLICT (linux_path) DO UPDATE SET
                owner               = EXCLUDED.owner,
                unc_path            = EXCLUDED.unc_path,
                accessible          = EXCLUDED.accessible,
                error               = EXCLUDED.error,
                filename            = EXCLUDED.filename,
                geometry_type       = EXCLUDED.geometry_type,
                feature_count       = EXCLUDED.feature_count,
                epsg                = EXCLUDED.epsg,
                crs_name            = EXCLUDED.crs_name,
                crs_wkt             = EXCLUDED.crs_wkt,
                crs_proj4           = EXCLUDED.crs_proj4,
                extent_minx         = EXCLUDED.extent_minx,
                extent_miny         = EXCLUDED.extent_miny,
                extent_maxx         = EXCLUDED.extent_maxx,
                extent_maxy         = EXCLUDED.extent_maxy,
                field_count         = EXCLUDED.field_count,
                schema_fingerprint  = EXCLUDED.schema_fingerprint,
                inferred_themes     = EXCLUDED.inferred_themes,
                garbage_flags       = EXCLUDED.garbage_flags,
                profiled_at         = now()
            RETURNING id
            """,
            {
                "owner":              _s(profile.get("owner")),
                "linux_path":         _s(profile.get("linux_path", "")),
                "unc_path":           _s(profile.get("unc_path", "")),
                "accessible":         profile.get("accessible", False),
                "error":              _s(profile.get("error")),
                "filename":           _s(profile.get("filename", "")),
                "geometry_type":      _s(profile.get("geometry_type")),
                "feature_count":      profile.get("feature_count"),
                "epsg":               profile.get("epsg"),
                "crs_name":           _s(profile.get("crs_name")),
                "crs_wkt":            _s(profile.get("crs_wkt")),
                "crs_proj4":          _s(profile.get("crs_proj4")),
                "extent_minx":        profile.get("extent_minx"),
                "extent_miny":        profile.get("extent_miny"),
                "extent_maxx":        profile.get("extent_maxx"),
                "extent_maxy":        profile.get("extent_maxy"),
                "field_count":        profile.get("field_count"),
                "schema_fingerprint": _s(profile.get("schema_fingerprint")),
                "inferred_themes":    path_tags.get("inferred_themes", []),
                "garbage_flags":      path_tags.get("garbage_flags_from_path", []),
            },
        )
        (profile_id,) = cur.fetchone()

        # Remove stale child rows before re-inserting
        cur.execute(
            "DELETE FROM datasprint.shp_field     WHERE profile_id = %s",
            (profile_id,),
        )
        cur.execute(
            "DELETE FROM datasprint.shp_geom_hash WHERE profile_id = %s",
            (profile_id,),
        )

        # Insert attribute fields
        fields = profile.get("fields", [])
        field_samples = profile.get("field_samples", {})
        if fields:
            field_rows = [
                (
                    profile_id,
                    _s(f["name"]),
                    _s(f["type"]),
                    f.get("width"),
                    f.get("precision"),
                    field_samples.get(f["name"], {}).get("distinct_count"),
                    field_samples.get(f["name"], {}).get("scanned_features"),
                    [fix_surrogates(v) for v in field_samples.get(f["name"], {}).get("sample_values", [])],
                )
                for f in fields
            ]
            psycopg2.extras.execute_values(
                cur,
                """
                INSERT INTO datasprint.shp_field
                    (profile_id, field_name, field_type, field_width, field_precision,
                     distinct_count, scanned_features, sample_values)
                VALUES %s
                """,
                field_rows,
            )

        # Insert geometry hashes
        geom_hashes = profile.get("geometry_hashes", [])
        if geom_hashes:
            psycopg2.extras.execute_values(
                cur,
                "INSERT INTO datasprint.shp_geom_hash (profile_id, hash_value) VALUES %s",
                [(profile_id, h) for h in geom_hashes],
            )

    conn.commit()
    return profile_id


# ---------------------------------------------------------------------------
# QGIS project + layer upsert
# ---------------------------------------------------------------------------

def upsert_qgis_project(conn, parsed: dict) -> int:
    """
    Insert or update a parsed QGIS project and replace its child layers.

    Uses project_path as the natural key. Layers are deleted and re-inserted
    on each upsert so they always reflect the latest parse.

    Returns the project id.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO datasprint.qgis_project
                (owner, project_name, project_path, error, parsed_at)
            VALUES
                (%(owner)s, %(project_name)s, %(project_path)s, %(error)s, now())
            ON CONFLICT (project_path) DO UPDATE SET
                owner        = EXCLUDED.owner,
                project_name = EXCLUDED.project_name,
                error        = EXCLUDED.error,
                parsed_at    = now()
            RETURNING id
            """,
            {
                "owner":        parsed.get("owner"),
                "project_name": parsed.get("project_name"),
                "project_path": parsed.get("project_path", ""),
                "error":        parsed.get("error"),
            },
        )
        (project_id,) = cur.fetchone()

        cur.execute(
            "DELETE FROM datasprint.qgis_layer WHERE project_id = %s",
            (project_id,),
        )

        layers = parsed.get("layers", [])
        if layers:
            psycopg2.extras.execute_values(
                cur,
                """
                INSERT INTO datasprint.qgis_layer
                    (project_id, layer_name, source, normalised_source,
                     provider, geometry_type, layer_type, group_name, group_path)
                VALUES %s
                """,
                [
                    (
                        project_id,
                        layer.get("layer_name"),
                        layer.get("source"),
                        layer.get("normalised_source"),
                        layer.get("provider"),
                        layer.get("geometry_type"),
                        layer.get("layer_type"),
                        layer.get("group_name"),
                        "/".join(layer.get("group_path", [])),
                    )
                    for layer in layers
                ],
            )

    conn.commit()
    return project_id


# ---------------------------------------------------------------------------
# QGIS relationship tables (usage + co-occurrence)
# ---------------------------------------------------------------------------

def write_qgis_relationships(conn, relationships: dict) -> None:
    """
    Rewrite the qgis_shapefile_usage and qgis_co_occurrence tables.

    These tables are fully derived from the parsed projects, so they are
    truncated and rebuilt on every run rather than upserted row-by-row.
    """
    usage = relationships.get("shapefile_usage", {})
    co_occ = relationships.get("co_occurrence", {})
    group_co_occ = relationships.get("group_co_occurrence", {})

    # Collect all pairs and merge both co-occurrence counts
    all_pairs = {}
    for key, count in co_occ.items():
        all_pairs.setdefault(key, [0, 0])[0] = count
    for key, count in group_co_occ.items():
        all_pairs.setdefault(key, [0, 0])[1] = count

    with conn.cursor() as cur:
        cur.execute("TRUNCATE datasprint.qgis_shapefile_usage RESTART IDENTITY")
        cur.execute("TRUNCATE datasprint.qgis_co_occurrence   RESTART IDENTITY")

        if usage:
            psycopg2.extras.execute_values(
                cur,
                """
                INSERT INTO datasprint.qgis_shapefile_usage
                    (shapefile, user_count, project_count, users, projects)
                VALUES %s
                """,
                [
                    (
                        shapefile,
                        info.get("user_count", 0),
                        info.get("project_count", 0),
                        info.get("users", []),
                        info.get("projects", []),
                    )
                    for shapefile, info in usage.items()
                ],
            )

        if all_pairs:
            psycopg2.extras.execute_values(
                cur,
                """
                INSERT INTO datasprint.qgis_co_occurrence
                    (file_a, file_b, project_co_occurrence, group_co_occurrence)
                VALUES %s
                """,
                [
                    (
                        parts[0],
                        parts[1],
                        counts[0],
                        counts[1],
                    )
                    for key, counts in all_pairs.items()
                    if len(parts := key.split(" <-> ")) == 2
                ],
            )

    conn.commit()
