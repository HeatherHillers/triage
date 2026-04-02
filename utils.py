"""
Utility functions for path mapping, logging, and common operations.
"""

import os
import logging
import hashlib
from pathlib import PureWindowsPath, PurePosixPath
import config


def setup_logging():
    """Configure logging to file and console."""
    os.makedirs(os.path.dirname(config.LOG_FILE), exist_ok=True)
    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL),
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(config.LOG_FILE),
            logging.StreamHandler(),
        ],
    )
    return logging.getLogger("profiler")


logger = setup_logging()


def linux_to_unc(linux_path: str) -> str:
    """
    Convert a Linux path to a Windows UNC path using the configured mappings.

    Mappings are tried longest-prefix-first to handle nested mounts correctly.
    Forward slashes are converted to backslashes.
    """
    # Sort mappings by prefix length descending so more specific mounts match first
    sorted_mappings = sorted(
        config.LINUX_TO_UNC_MAPPINGS, key=lambda m: len(m[0]), reverse=True
    )
    for linux_prefix, unc_prefix in sorted_mappings:
        # Normalise: ensure linux prefix does not have trailing slash
        linux_prefix = linux_prefix.rstrip("/")
        if linux_path == linux_prefix or linux_path.startswith(linux_prefix + "/"):
            remainder = linux_path[len(linux_prefix) :]
            # Convert forward slashes to backslashes
            remainder = remainder.replace("/", "\\")
            return unc_prefix + remainder

    logger.warning(f"No path mapping found for: {linux_path}")
    return linux_path  # Return original if no mapping found


def read_inventory(inventory_file: str = None) -> list[dict]:
    """
    Read the Linux-generated inventory file.

    Returns a list of dicts with keys: owner, linux_path, unc_path
    """
    inv_file = inventory_file or config.LINUX_INVENTORY_FILE
    entries = []
    with open(inv_file, "r", encoding="utf-8", errors="replace") as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(config.INVENTORY_DELIMITER)
            if len(parts) < 2:
                logger.warning(f"Skipping malformed line {line_no}: {line[:80]}")
                continue
            owner = parts[0].strip()
            linux_path = parts[1].strip()
            unc_path = linux_to_unc(linux_path)
            entries.append(
                {
                    "owner": owner,
                    "linux_path": linux_path,
                    "unc_path": unc_path,
                }
            )
    logger.info(f"Read {len(entries)} entries from inventory file")
    return entries


def hash_wkt(wkt: str) -> str:
    """Return a short hash of a WKT geometry string for duplicate detection."""
    return hashlib.md5(wkt.encode("utf-8")).hexdigest()[:12]


def fix_surrogates(s: str) -> str:
    """
    Re-decode a string that contains surrogate-escaped bytes (e.g. \udcc4)
    as Latin-1 so it becomes valid UTF-8 for Postgres.

    OGR returns DBF field values via surrogateescape when the DBF is not
    encoded in UTF-8 (e.g. Windows-1252 / Latin-1 files with umlauts).
    """
    try:
        raw = s.encode("utf-8", "surrogateescape")
        return raw.decode("latin-1")
    except Exception:
        return s.encode("utf-8", "replace").decode("utf-8")


def parse_path_tags(filepath: str) -> dict:
    """
    Extract meaningful tags from a file path.

    Looks for year patterns, common GIS keywords, project names, etc.
    Returns a dict of extracted metadata.
    """
    import re

    parts = PureWindowsPath(filepath).parts if "\\" in filepath else PurePosixPath(filepath).parts
    path_str = filepath.lower()

    tags = {
        "filename": os.path.splitext(os.path.basename(filepath))[0],
        "directory": os.path.dirname(filepath),
        "path_depth": len(parts),
        "path_components": [p for p in parts if p not in ("\\\\", "/", ".", "..")],
    }

    # Extract years from path
    years = re.findall(r"(?:^|[_\-/\\])(\d{4})(?:$|[_\-/\\])", filepath)
    years = [y for y in years if 1980 <= int(y) <= 2030]
    if years:
        tags["years_in_path"] = years

    # Look for common keywords that suggest data themes
    theme_keywords = {
        "parcel": "cadastral",
        "cadastr": "cadastral",
        "lot": "cadastral",
        "zone": "planning",
        "zoning": "planning",
        "landuse": "planning",
        "land_use": "planning",
        "plan": "planning",
        "road": "transport",
        "street": "transport",
        "transport": "transport",
        "rail": "transport",
        "highway": "transport",
        "water": "hydrology",
        "flood": "hydrology",
        "river": "hydrology",
        "creek": "hydrology",
        "drain": "hydrology",
        "storm": "hydrology",
        "sewer": "utilities",
        "pipe": "utilities",
        "electric": "utilities",
        "power": "utilities",
        "gas": "utilities",
        "telecom": "utilities",
        "contour": "terrain",
        "elevation": "terrain",
        "dem": "terrain",
        "dtm": "terrain",
        "lidar": "terrain",
        "topo": "terrain",
        "survey": "survey",
        "gps": "survey",
        "boundary": "administrative",
        "council": "administrative",
        "municipal": "administrative",
        "aerial": "imagery",
        "ortho": "imagery",
        "photo": "imagery",
        "environ": "environment",
        "habitat": "environment",
        "vegetation": "environment",
        "flora": "environment",
        "fauna": "environment",
        "heritage": "heritage",
        "historic": "heritage",
        "archae": "heritage",
        "soil": "geology",
        "geol": "geology",
        "bore": "geology",
        "asset": "asset_management",
        "maintenance": "asset_management",
        "inspection": "asset_management",
        "temp": "temporary",
        "tmp": "temporary",
        "test": "temporary",
        "backup": "temporary",
        "copy": "temporary",
        "old": "temporary",
        "draft": "temporary",
        "scratch": "temporary",
        "delete": "temporary",
        "archive": "archive",
        "final": "deliverable",
        "approved": "deliverable",
        "publish": "deliverable",
    }

    found_themes = set()
    for keyword, theme in theme_keywords.items():
        if keyword in path_str:
            found_themes.add(theme)
    tags["inferred_themes"] = sorted(found_themes)

    # Flag potential garbage indicators from path alone
    garbage_indicators = {"temporary"}
    tags["garbage_flags_from_path"] = sorted(found_themes & garbage_indicators)

    return tags
