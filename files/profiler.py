"""
Shapefile profiler.

Uses OGR (via osgeo.ogr) to extract schema, spatial extent, CRS, field
value samples, and geometry hashes from each shapefile.

Results are written to the datasprint schema in Postgres via db.py.
"""

from osgeo import ogr, osr

import config
import db
from utils import logger, read_inventory, hash_wkt, parse_path_tags

# Enable OGR exceptions for cleaner error handling
ogr.UseExceptions()
osr.UseExceptions()


def profile_shapefile(unc_path: str) -> dict:
    """
    Profile a single shapefile and return a dict of metadata.

    Returns None if the file cannot be opened.
    """
    result = {
        "unc_path": unc_path,
        "accessible": False,
        "error": None,
    }

    try:
        ds = ogr.Open(unc_path, 0)  # 0 = read-only
        if ds is None:
            result["error"] = "OGR could not open file"
            return result

        result["accessible"] = True
        layer = ds.GetLayer(0)
        layer_defn = layer.GetLayerDefn()

        # ---- Geometry type ----
        geom_type_int = layer_defn.GetGeomType()
        result["geometry_type"] = ogr.GeometryTypeToName(geom_type_int)

        # ---- Feature count ----
        feature_count = layer.GetFeatureCount()
        result["feature_count"] = feature_count

        # ---- Spatial extent ----
        try:
            extent = layer.GetExtent()  # (minX, maxX, minY, maxY)
            result["extent_minx"] = extent[0]
            result["extent_maxx"] = extent[1]
            result["extent_miny"] = extent[2]
            result["extent_maxy"] = extent[3]
        except Exception:
            result["extent_minx"] = None
            result["extent_maxx"] = None
            result["extent_miny"] = None
            result["extent_maxy"] = None

        # ---- CRS / Projection ----
        srs = layer.GetSpatialRef()
        if srs:
            result["crs_wkt"] = srs.ExportToWkt()
            result["crs_proj4"] = srs.ExportToProj4()
            # Try to get EPSG code
            srs.AutoIdentifyEPSG()
            epsg = srs.GetAuthorityCode(None)
            result["epsg"] = int(epsg) if epsg else None
            result["crs_name"] = srs.GetName() if hasattr(srs, "GetName") else srs.GetAttrValue("PROJCS") or srs.GetAttrValue("GEOGCS")
        else:
            result["crs_wkt"] = None
            result["crs_proj4"] = None
            result["epsg"] = None
            result["crs_name"] = None

        # ---- Field schema ----
        fields = []
        for i in range(layer_defn.GetFieldCount()):
            field_defn = layer_defn.GetFieldDefn(i)
            fields.append(
                {
                    "name": field_defn.GetName(),
                    "type": field_defn.GetTypeName(),
                    "width": field_defn.GetWidth(),
                    "precision": field_defn.GetPrecision(),
                }
            )
        result["fields"] = fields
        result["field_names"] = [f["name"] for f in fields]
        result["field_count"] = len(fields)

        # ---- Schema fingerprint ----
        # A canonical string representing the schema for duplicate detection
        schema_parts = []
        for f in fields:
            schema_parts.append(f"{f['name']}:{f['type']}")
        result["schema_fingerprint"] = "|".join(sorted(schema_parts))

        # ---- Field value sampling ----
        field_samples = {}
        scan_limit = config.FIELD_SCAN_LIMIT or feature_count
        sample_limit = config.FIELD_SAMPLE_LIMIT

        layer.ResetReading()
        scanned = 0
        distinct_values = {f["name"]: set() for f in fields}

        for feature in layer:
            if scanned >= scan_limit:
                break
            for f in fields:
                val = feature.GetField(f["name"])
                if val is not None:
                    distinct_values[f["name"]].add(str(val))
            scanned += 1

        for fname, vals in distinct_values.items():
            sorted_vals = sorted(vals)
            field_samples[fname] = {
                "distinct_count": len(vals),
                "sample_values": sorted_vals[:sample_limit],
                "scanned_features": scanned,
            }
        result["field_samples"] = field_samples

        # ---- Geometry hash samples for duplicate detection ----
        if feature_count > 0:
            sample_size = min(config.GEOMETRY_HASH_SAMPLE_SIZE, feature_count)
            if feature_count <= sample_size:
                indices = list(range(feature_count))
            else:
                step = feature_count / sample_size
                indices = [int(i * step) for i in range(sample_size)]

            geom_hashes = []
            for idx in indices:
                layer.SetNextByIndex(idx)
                feat = layer.GetNextFeature()
                if feat:
                    geom = feat.GetGeometryRef()
                    if geom:
                        geom_hashes.append(hash_wkt(geom.ExportToWkt()))
                    else:
                        geom_hashes.append("NULL_GEOM")
            result["geometry_hashes"] = geom_hashes
        else:
            result["geometry_hashes"] = []

        ds = None  # Close dataset

    except Exception as e:
        result["error"] = f"{type(e).__name__}: {str(e)}"
        logger.error(f"Error profiling {unc_path}: {result['error']}")

    return result


def run_profiler(inventory_file: str = None):
    """
    Run the profiler across all shapefiles in the inventory.

    Each profile is written to the datasprint schema in Postgres as it is
    processed, so progress is preserved if the run is interrupted.
    Inaccessible files are recorded with accessible=false rather than skipped.
    """
    entries = read_inventory(inventory_file)
    logger.info(f"Profiling {len(entries)} shapefiles...")

    conn = db.get_connection()
    db.ensure_schema(conn)
    logger.info("Connected to database and ensured datasprint schema exists.")

    processed = 0
    errors = 0

    RECONNECT_EVERY = 500   # refresh connection to avoid session bloat
    VACUUM_EVERY    = 500   # keep dead-tuple count manageable

    for i, entry in enumerate(entries):
        if i % 100 == 0:
            logger.info(f"Progress: {i}/{len(entries)} ({i * 100 // len(entries)}%)")

        # Periodic maintenance ---------------------------------------------------
        if i > 0 and i % RECONNECT_EVERY == 0:
            conn.close()
            conn = db.get_connection()
            logger.info(f"Reconnected to database at record {i}")

        if i > 0 and i % VACUUM_EVERY == 0:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("VACUUM ANALYZE datasprint.shp_field")
                cur.execute("VACUUM ANALYZE datasprint.shp_geom_hash")
            conn.autocommit = False
            logger.info(f"VACUUM ANALYZE run at record {i}")
        # ------------------------------------------------------------------------

        profile = profile_shapefile(entry["unc_path"])
        profile["owner"] = entry["owner"]
        profile["linux_path"] = entry["linux_path"]

        path_tags = parse_path_tags(entry["linux_path"])
        profile["filename"] = path_tags["filename"]
        profile["path_tags"] = path_tags

        db.upsert_profile(conn, profile)
        processed += 1
        if profile.get("error"):
            errors += 1

    conn.close()
    logger.info(f"Profiling complete. {processed} written to datasprint, {errors} errors.")


if __name__ == "__main__":
    run_profiler()
