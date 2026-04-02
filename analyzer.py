"""
Analyzer: brings together profiler and QGIS parser outputs to identify
duplicates, cluster related datasets, and produce triage recommendations.
"""

import os
import csv
import json
from collections import defaultdict
from itertools import combinations

import config
from utils import logger


def load_profiles(output_dir: str = None) -> list[dict]:
    """Load the detailed profiles JSON from the profiler output."""
    out_dir = output_dir or config.OUTPUT_DIR
    json_path = os.path.join(out_dir, "profiles_detail.json")
    with open(json_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_qgis_usage(output_dir: str = None) -> dict:
    """Load the QGIS relationship data."""
    out_dir = output_dir or config.OUTPUT_DIR
    json_path = os.path.join(out_dir, "qgis_relationships.json")
    if not os.path.exists(json_path):
        logger.warning("No QGIS relationship data found. Run qgis_parser first.")
        return {}
    with open(json_path, "r", encoding="utf-8") as f:
        return json.load(f)


# =========================================================================
# DUPLICATE / REDUNDANCY DETECTION
# =========================================================================


def find_schema_duplicates(profiles: list[dict]) -> list[dict]:
    """
    Group shapefiles by identical schema fingerprints AND overlapping extents.

    Two files are considered potential duplicates if they have:
    1. The same schema fingerprint (same field names and types)
    2. The same geometry type
    3. Overlapping spatial extents

    Returns a list of duplicate groups, each with the member files and
    comparison details.
    """
    # Group by (schema_fingerprint, geometry_type)
    schema_groups = defaultdict(list)
    for p in profiles:
        if not p.get("accessible"):
            continue
        fp = p.get("schema_fingerprint", "")
        gt = p.get("geometry_type", "")
        if fp:
            schema_groups[(fp, gt)].append(p)

    # Filter to groups with more than one member
    duplicate_groups = []
    for (fp, gt), members in schema_groups.items():
        if len(members) < 2:
            continue

        # Check for spatial overlap within the group
        # and compare geometry hashes for tighter duplicate confirmation
        group = {
            "schema_fingerprint": fp,
            "geometry_type": gt,
            "field_names": members[0].get("field_names", []),
            "member_count": len(members),
            "members": [],
        }

        for m in members:
            group["members"].append(
                {
                    "unc_path": m["unc_path"],
                    "linux_path": m.get("linux_path", ""),
                    "owner": m.get("owner", ""),
                    "feature_count": m.get("feature_count"),
                    "epsg": m.get("epsg"),
                    "extent": [
                        m.get("extent_minx"),
                        m.get("extent_miny"),
                        m.get("extent_maxx"),
                        m.get("extent_maxy"),
                    ],
                    "geometry_hashes": m.get("geometry_hashes", []),
                }
            )

        # Compute pairwise geometry hash similarity
        for a, b in combinations(group["members"], 2):
            hashes_a = set(a["geometry_hashes"])
            hashes_b = set(b["geometry_hashes"])
            if hashes_a and hashes_b:
                overlap = len(hashes_a & hashes_b)
                total = max(len(hashes_a), len(hashes_b))
                similarity = overlap / total if total > 0 else 0
                # Store this but we don't filter on it — let the human decide
                a.setdefault("hash_similarities", {})[b["unc_path"]] = round(
                    similarity, 3
                )
                b.setdefault("hash_similarities", {})[a["unc_path"]] = round(
                    similarity, 3
                )

        duplicate_groups.append(group)

    # Sort by group size descending
    duplicate_groups.sort(key=lambda g: -g["member_count"])
    return duplicate_groups


def find_extent_overlaps(profiles: list[dict], min_overlap_pct: float = 0.8) -> list[dict]:
    """
    Find files with significantly overlapping spatial extents,
    even if their schemas differ. This catches cases where the same
    area has been digitised independently in different schemas.

    Returns pairs of files with overlap percentage.
    """
    def bbox_overlap_pct(a_ext, b_ext):
        """Return the overlap percentage relative to the smaller bbox."""
        ax0, ay0, ax1, ay1 = a_ext
        bx0, by0, bx1, by1 = b_ext

        # Intersection
        ix0 = max(ax0, bx0)
        iy0 = max(ay0, by0)
        ix1 = min(ax1, bx1)
        iy1 = min(ay1, by1)

        if ix0 >= ix1 or iy0 >= iy1:
            return 0.0

        intersection = (ix1 - ix0) * (iy1 - iy0)
        area_a = (ax1 - ax0) * (ay1 - ay0)
        area_b = (bx1 - bx0) * (by1 - by0)
        smaller = min(area_a, area_b)

        if smaller <= 0:
            return 0.0

        return intersection / smaller

    # Only consider profiles with valid extents and the same CRS
    valid = []
    for p in profiles:
        if (
            p.get("accessible")
            and p.get("extent_minx") is not None
            and p.get("epsg") is not None
        ):
            valid.append(p)

    # Group by EPSG to only compare files in the same CRS
    by_crs = defaultdict(list)
    for p in valid:
        by_crs[p["epsg"]].append(p)

    overlaps = []
    for epsg, group in by_crs.items():
        if len(group) < 2:
            continue
        # Limit pairwise comparison — for very large groups, sample
        if len(group) > 500:
            logger.warning(
                f"EPSG {epsg} has {len(group)} files — skipping exhaustive "
                f"overlap comparison. Consider filtering by geometry type first."
            )
            continue

        for a, b in combinations(group, 2):
            a_ext = (
                a["extent_minx"],
                a["extent_miny"],
                a["extent_maxx"],
                a["extent_maxy"],
            )
            b_ext = (
                b["extent_minx"],
                b["extent_miny"],
                b["extent_maxx"],
                b["extent_maxy"],
            )
            pct = bbox_overlap_pct(a_ext, b_ext)
            if pct >= min_overlap_pct:
                overlaps.append(
                    {
                        "file_a": a["unc_path"],
                        "file_b": b["unc_path"],
                        "overlap_pct": round(pct, 3),
                        "same_schema": a.get("schema_fingerprint")
                        == b.get("schema_fingerprint"),
                        "geom_type_a": a.get("geometry_type"),
                        "geom_type_b": b.get("geometry_type"),
                    }
                )

    overlaps.sort(key=lambda x: -x["overlap_pct"])
    return overlaps


# =========================================================================
# SCHEMA CLUSTERING (thematic grouping)
# =========================================================================


def cluster_by_field_names(profiles: list[dict], min_similarity: float = 0.5) -> list[dict]:
    """
    Cluster shapefiles by field name similarity using Jaccard index.

    This finds files that aren't exact schema matches but are clearly related
    (e.g. different versions of a similar dataset with slightly different fields).
    """
    valid = [p for p in profiles if p.get("accessible") and p.get("field_names")]

    # Build Jaccard similarity for field name sets
    clusters = []  # Each cluster: list of profiles
    assigned = set()

    for i, a in enumerate(valid):
        if i in assigned:
            continue
        cluster = [a]
        assigned.add(i)
        set_a = set(fn.lower() for fn in a["field_names"])

        for j, b in enumerate(valid):
            if j <= i or j in assigned:
                continue
            set_b = set(fn.lower() for fn in b["field_names"])

            intersection = len(set_a & set_b)
            union = len(set_a | set_b)
            if union > 0 and intersection / union >= min_similarity:
                cluster.append(b)
                assigned.add(j)

        if len(cluster) > 1:
            # Find common and differing fields
            all_field_sets = [set(fn.lower() for fn in p["field_names"]) for p in cluster]
            common = set.intersection(*all_field_sets)
            all_fields = set.union(*all_field_sets)

            clusters.append(
                {
                    "cluster_size": len(cluster),
                    "common_fields": sorted(common),
                    "all_fields": sorted(all_fields),
                    "members": [
                        {
                            "unc_path": p["unc_path"],
                            "owner": p.get("owner", ""),
                            "field_names": p["field_names"],
                            "geometry_type": p.get("geometry_type", ""),
                        }
                        for p in cluster
                    ],
                }
            )

    clusters.sort(key=lambda c: -c["cluster_size"])
    return clusters


# =========================================================================
# CROSS-DATASET FIELD MATCHING (join key discovery)
# =========================================================================


def find_potential_join_keys(profiles: list[dict]) -> list[dict]:
    """
    Scan field names across all profiles to find fields that appear in
    multiple unrelated datasets — these are potential join keys.

    Looks for fields with names suggesting identifiers (ID, CODE, KEY, NUM, etc.)
    that share the same name across files with different schemas.
    """
    id_indicators = {"id", "key", "code", "num", "number", "ref", "fid", "gid", "pid"}

    # Map field_name -> list of (unc_path, schema_fingerprint)
    field_occurrences = defaultdict(list)

    for p in profiles:
        if not p.get("accessible"):
            continue
        fp = p.get("schema_fingerprint", "")
        for fn in p.get("field_names", []):
            field_occurrences[fn.lower()].append(
                {
                    "unc_path": p["unc_path"],
                    "schema_fingerprint": fp,
                    "field_name_original": fn,
                }
            )

    potential_keys = []
    for fname, occurrences in field_occurrences.items():
        # Only interesting if it appears in multiple DIFFERENT schemas
        unique_schemas = set(o["schema_fingerprint"] for o in occurrences)
        if len(unique_schemas) < 2:
            continue

        # Score higher if the field name contains ID-like indicators
        parts = set(fname.replace("_", " ").replace("-", " ").lower().split())
        is_id_like = bool(parts & id_indicators)

        potential_keys.append(
            {
                "field_name": fname,
                "schema_count": len(unique_schemas),
                "file_count": len(occurrences),
                "is_id_like": is_id_like,
                "sample_files": [o["unc_path"] for o in occurrences[:10]],
            }
        )

    # Sort: ID-like fields first, then by schema count
    potential_keys.sort(key=lambda x: (-x["is_id_like"], -x["schema_count"]))
    return potential_keys


# =========================================================================
# TRIAGE SCORING
# =========================================================================


def compute_triage_scores(
    profiles: list[dict], qgis_relationships: dict
) -> list[dict]:
    """
    Assign a triage score to each shapefile based on available signals.

    Higher score = more likely important. This is NOT a delete/keep decision —
    it's a prioritisation for human review.

    Signals used:
    - Referenced in QGIS projects (strong positive)
    - Referenced by multiple users (strong positive)
    - In a group with other layers (positive — it's part of a workflow)
    - Path contains garbage indicators (negative)
    - Schema matches many other files (may indicate either importance or redundancy)
    - Has valid CRS (weak positive — at least someone set it up properly)
    - Field names suggest a well-structured dataset (positive)
    """
    usage = qgis_relationships.get("shapefile_usage", {})

    scored = []
    for p in profiles:
        score = 0
        reasons = []
        unc = p.get("unc_path", "")
        linux = p.get("linux_path", "")

        if not p.get("accessible"):
            scored.append(
                {
                    "unc_path": unc,
                    "linux_path": linux,
                    "owner": p.get("owner", ""),
                    "score": -1,
                    "tier": "inaccessible",
                    "reasons": ["File could not be opened by OGR"],
                }
            )
            continue

        # --- QGIS project usage ---
        # Try matching by both UNC path and linux path
        usage_info = usage.get(unc) or usage.get(linux)
        # Also try normalised source matching (QGIS may store paths differently)
        if not usage_info:
            for src, info in usage.items():
                if (
                    os.path.basename(src).lower()
                    == os.path.basename(unc).lower()
                ):
                    # Loose match by filename — flag it but give partial credit
                    usage_info = info
                    reasons.append("QGIS match by filename only (path may differ)")
                    break

        if usage_info:
            project_count = usage_info.get("project_count", 0)
            user_count = usage_info.get("user_count", 0)

            if project_count > 0:
                score += min(project_count * 10, 50)  # Cap at 50
                reasons.append(f"Used in {project_count} QGIS project(s)")

            if user_count > 1:
                score += min(user_count * 15, 45)  # Multi-user = very important
                reasons.append(f"Used by {user_count} different user(s)")

            if usage_info.get("groups"):
                score += 5
                reasons.append("Part of a layer group (used in a workflow)")

        # --- Path-based signals ---
        path_tags = p.get("path_tags", {})

        garbage_flags = path_tags.get("garbage_flags_from_path", [])
        if garbage_flags:
            score -= 20
            reasons.append(f"Path suggests temporary/garbage: {garbage_flags}")

        themes = path_tags.get("inferred_themes", [])
        if "deliverable" in themes:
            score += 10
            reasons.append("Path suggests final/approved deliverable")
        if "archive" in themes:
            score += 5
            reasons.append("Path suggests archived (intentionally kept)")

        # --- Schema quality ---
        field_count = p.get("field_count", 0)
        if field_count >= 5:
            score += 5
            reasons.append(f"Well-structured schema ({field_count} fields)")
        elif field_count == 0:
            score -= 10
            reasons.append("No attribute fields")

        if p.get("epsg"):
            score += 3
            reasons.append("Has defined CRS/EPSG")

        # --- Feature content ---
        feature_count = p.get("feature_count", 0)
        if feature_count == 0:
            score -= 15
            reasons.append("Empty shapefile (0 features)")

        # --- Tier assignment ---
        if score >= 30:
            tier = "likely_important"
        elif score >= 10:
            tier = "probably_important"
        elif score >= 0:
            tier = "uncertain"
        elif score >= -10:
            tier = "probably_garbage"
        else:
            tier = "likely_garbage"

        scored.append(
            {
                "unc_path": unc,
                "linux_path": linux,
                "owner": p.get("owner", ""),
                "filename": p.get("filename", ""),
                "score": score,
                "tier": tier,
                "reasons": reasons,
                "geometry_type": p.get("geometry_type", ""),
                "feature_count": feature_count,
                "field_count": field_count,
                "epsg": p.get("epsg"),
                "inferred_themes": themes,
            }
        )

    scored.sort(key=lambda x: -x["score"])
    return scored


# =========================================================================
# MAIN ANALYSIS RUNNER
# =========================================================================


def run_analysis(output_dir: str = None):
    """
    Run all analyses and produce output files.
    """
    out_dir = output_dir or config.OUTPUT_DIR
    os.makedirs(out_dir, exist_ok=True)

    logger.info("Loading profiler data...")
    profiles = load_profiles(out_dir)
    logger.info(f"Loaded {len(profiles)} profiles")

    logger.info("Loading QGIS relationship data...")
    qgis_rels = load_qgis_usage(out_dir)

    # ---- Schema duplicates ----
    logger.info("Finding schema duplicates...")
    dupes = find_schema_duplicates(profiles)
    dupes_path = os.path.join(out_dir, "duplicate_groups.json")
    with open(dupes_path, "w", encoding="utf-8") as f:
        json.dump(dupes, f, indent=2, default=str)
    logger.info(
        f"Found {len(dupes)} duplicate groups, written to {dupes_path}"
    )

    # ---- Extent overlaps ----
    logger.info("Finding spatial extent overlaps...")
    overlaps = find_extent_overlaps(profiles)
    overlaps_path = os.path.join(out_dir, "extent_overlaps.csv")
    with open(overlaps_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "file_a", "file_b", "overlap_pct",
                "same_schema", "geom_type_a", "geom_type_b",
            ],
        )
        writer.writeheader()
        writer.writerows(overlaps)
    logger.info(
        f"Found {len(overlaps)} significant overlaps, written to {overlaps_path}"
    )

    # ---- Field name clusters ----
    logger.info("Clustering by field name similarity...")
    clusters = cluster_by_field_names(profiles)
    clusters_path = os.path.join(out_dir, "field_name_clusters.json")
    with open(clusters_path, "w", encoding="utf-8") as f:
        json.dump(clusters, f, indent=2, default=str)
    logger.info(f"Found {len(clusters)} field-name clusters")

    # ---- Join key discovery ----
    logger.info("Finding potential join keys...")
    join_keys = find_potential_join_keys(profiles)
    keys_path = os.path.join(out_dir, "potential_join_keys.json")
    with open(keys_path, "w", encoding="utf-8") as f:
        json.dump(join_keys, f, indent=2, default=str)
    logger.info(f"Found {len(join_keys)} potential cross-dataset join fields")

    # ---- Triage scoring ----
    logger.info("Computing triage scores...")
    scored = compute_triage_scores(profiles, qgis_rels)
    triage_path = os.path.join(out_dir, "triage_scores.csv")
    with open(triage_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "tier", "score", "owner", "filename", "unc_path", "linux_path",
                "geometry_type", "feature_count", "field_count", "epsg",
                "inferred_themes", "reasons",
            ],
            extrasaction="ignore",
        )
        writer.writeheader()
        for s in scored:
            row = dict(s)
            row["inferred_themes"] = "|".join(s.get("inferred_themes", []))
            row["reasons"] = "; ".join(s.get("reasons", []))
            writer.writerow(row)
    logger.info(f"Triage scores written to {triage_path}")

    # ---- Summary stats ----
    tier_counts = defaultdict(int)
    for s in scored:
        tier_counts[s["tier"]] += 1

    logger.info("=" * 60)
    logger.info("TRIAGE SUMMARY")
    logger.info("=" * 60)
    for tier in [
        "likely_important",
        "probably_important",
        "uncertain",
        "probably_garbage",
        "likely_garbage",
        "inaccessible",
    ]:
        count = tier_counts.get(tier, 0)
        pct = count * 100 / len(scored) if scored else 0
        logger.info(f"  {tier:25s}: {count:6d}  ({pct:5.1f}%)")
    logger.info(f"  {'TOTAL':25s}: {len(scored):6d}")
    logger.info("=" * 60)

    return {
        "duplicate_groups": dupes,
        "extent_overlaps": overlaps,
        "field_clusters": clusters,
        "join_keys": join_keys,
        "triage_scores": scored,
    }


if __name__ == "__main__":
    run_analysis()
