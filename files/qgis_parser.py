"""
QGIS Project File Parser.

Parses .qgs and .qgz project files to extract:
  - Which shapefiles are referenced by each project
  - How layers are grouped within projects
  - Which users are using which shapefiles
  - Co-occurrence relationships (files used together)

QGIS project files are XML (.qgs) or zipped XML (.qgz).
"""

import os
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from itertools import combinations

import config
import db
from utils import logger


def find_qgis_projects(root_dir: str) -> list[dict]:
    """
    Recursively find all .qgs and .qgz files under the root directory.

    Returns list of dicts with: project_path, owner (from directory structure),
    project_name.
    """
    projects = []
    root = Path(root_dir)

    for dirpath, dirnames, filenames in os.walk(root_dir):
        for fname in filenames:
            if fname.lower().endswith((".qgs", ".qgz")):
                full_path = os.path.join(dirpath, fname)

                # Derive owner from first directory level under root
                try:
                    rel = Path(dirpath).relative_to(root)
                    owner = rel.parts[0] if rel.parts else "unknown"
                except ValueError:
                    owner = "unknown"

                projects.append(
                    {
                        "project_path": full_path,
                        "project_name": os.path.splitext(fname)[0],
                        "owner": owner,
                    }
                )

    logger.info(f"Found {len(projects)} QGIS project files under {root_dir}")
    return projects


def read_qgs_xml(project_path: str) -> ET.Element:
    """
    Read a QGIS project file and return the XML root element.
    Handles both .qgs (plain XML) and .qgz (zipped) formats.
    """
    if project_path.lower().endswith(".qgz"):
        with zipfile.ZipFile(project_path, "r") as zf:
            # The .qgs file inside the .qgz typically has the same base name
            qgs_names = [n for n in zf.namelist() if n.lower().endswith(".qgs")]
            if not qgs_names:
                raise ValueError(f"No .qgs file found inside {project_path}")
            with zf.open(qgs_names[0]) as qgs_file:
                return ET.parse(qgs_file).getroot()
    else:
        return ET.parse(project_path).getroot()


def extract_layers(root: ET.Element) -> list[dict]:
    """
    Extract layer information from QGIS project XML.

    Returns a list of dicts with: layer_name, source, provider, group, geometry_type.
    """
    layers = []

    # QGIS 3.x uses <maplayers><maplayer>... structure
    for maplayer in root.iter("maplayer"):
        layer_info = {
            "layer_name": None,
            "source": None,
            "provider": None,
            "geometry_type": maplayer.get("geometry", ""),
            "layer_type": maplayer.get("type", ""),
        }

        # Layer name
        layername_el = maplayer.find("layername")
        if layername_el is not None and layername_el.text:
            layer_info["layer_name"] = layername_el.text

        # Data source
        datasource_el = maplayer.find("datasource")
        if datasource_el is not None and datasource_el.text:
            layer_info["source"] = datasource_el.text

        # Provider
        provider_el = maplayer.find("provider")
        if provider_el is not None and provider_el.text:
            layer_info["provider"] = provider_el.text

        # Layer ID (useful for group mapping)
        id_el = maplayer.find("id")
        if id_el is not None and id_el.text:
            layer_info["layer_id"] = id_el.text

        layers.append(layer_info)

    return layers


def extract_groups(root: ET.Element) -> dict:
    """
    Extract layer group/tree structure from QGIS project XML.

    Returns a dict mapping layer_id -> list of group names (path from root).
    QGIS stores the layer tree in <layer-tree-group> elements.
    """
    layer_groups = {}

    def walk_tree(element, path=None):
        if path is None:
            path = []

        for child in element:
            if child.tag == "layer-tree-group":
                group_name = child.get("name", "unnamed_group")
                new_path = path + [group_name]
                walk_tree(child, new_path)
            elif child.tag == "layer-tree-layer":
                layer_id = child.get("id", "")
                layer_name = child.get("name", "")
                if layer_id:
                    layer_groups[layer_id] = {
                        "group_path": path,
                        "group_name": path[-1] if path else "(root)",
                        "layer_name": layer_name,
                    }

    # Find the layer-tree-group root
    tree_root = root.find(".//layer-tree-group")
    if tree_root is not None:
        walk_tree(tree_root)

    return layer_groups


def normalise_shapefile_source(source: str) -> str:
    """
    Extract and normalise the shapefile path from a QGIS datasource string.

    QGIS datasource strings can include various parameters after the path,
    separated by '|'. For shapefiles, we want just the path.
    Also handles relative paths and different path separators.
    """
    if not source:
        return ""

    # Strip any OGR parameters (|layername=..., |subset=..., etc.)
    path = source.split("|")[0].strip()

    # Normalise path separators
    path = path.replace("/", "\\") if "\\\\" in path else path

    return path


def parse_project(project_info: dict) -> dict:
    """
    Parse a single QGIS project and extract all layer and relationship info.
    """
    result = {
        "project_path": project_info["project_path"],
        "project_name": project_info["project_name"],
        "owner": project_info["owner"],
        "layers": [],
        "groups": {},
        "shapefile_sources": [],
        "error": None,
    }

    try:
        root = read_qgs_xml(project_info["project_path"])
        layers = extract_layers(root)
        groups = extract_groups(root)

        shapefile_sources = []

        for layer in layers:
            # Merge group info if available
            layer_id = layer.get("layer_id", "")
            if layer_id in groups:
                layer["group_path"] = groups[layer_id]["group_path"]
                layer["group_name"] = groups[layer_id]["group_name"]
            else:
                layer["group_path"] = []
                layer["group_name"] = "(root)"

            # Identify shapefile layers
            source = layer.get("source", "") or ""
            provider = (layer.get("provider", "") or "").lower()

            is_shapefile = False
            if provider == "ogr" and ".shp" in source.lower():
                is_shapefile = True
            elif source.lower().endswith(".shp"):
                is_shapefile = True

            if is_shapefile:
                normalised = normalise_shapefile_source(source)
                layer["normalised_source"] = normalised
                shapefile_sources.append(normalised)

            result["layers"].append(layer)

        result["shapefile_sources"] = list(set(shapefile_sources))
        result["groups"] = groups

    except Exception as e:
        result["error"] = f"{type(e).__name__}: {str(e)}"
        logger.error(
            f"Error parsing {project_info['project_path']}: {result['error']}"
        )

    return result


def build_relationships(parsed_projects: list[dict]) -> dict:
    """
    Analyse parsed projects to build relationship maps:

    1. shapefile_usage: which projects and users reference each shapefile
    2. co_occurrence: which shapefiles appear together in the same project
    3. group_co_occurrence: which shapefiles appear in the same layer group
    4. user_usage: which shapefiles each user works with
    """

    shapefile_usage = defaultdict(
        lambda: {"projects": [], "users": set(), "groups": []}
    )
    co_occurrence = defaultdict(int)  # (file_a, file_b) -> count
    group_co_occurrence = defaultdict(int)
    user_usage = defaultdict(set)

    for proj in parsed_projects:
        if proj.get("error"):
            continue

        owner = proj["owner"]
        project_name = proj["project_name"]
        shp_sources = proj["shapefile_sources"]

        # --- Shapefile usage ---
        for src in shp_sources:
            shapefile_usage[src]["projects"].append(project_name)
            shapefile_usage[src]["users"].add(owner)
            user_usage[owner].add(src)

        # --- Project-level co-occurrence ---
        for a, b in combinations(sorted(set(shp_sources)), 2):
            co_occurrence[(a, b)] += 1

        # --- Group-level co-occurrence ---
        # Group shapefiles by their layer group within this project
        group_members = defaultdict(list)
        for layer in proj["layers"]:
            if layer.get("normalised_source"):
                group_key = "/".join(layer.get("group_path", []))
                group_members[group_key].append(layer["normalised_source"])

        for group_key, members in group_members.items():
            unique_members = sorted(set(members))
            for a, b in combinations(unique_members, 2):
                group_co_occurrence[(a, b)] += 1

            # Also record group membership in usage
            for src in unique_members:
                shapefile_usage[src]["groups"].append(
                    f"{project_name}/{group_key}" if group_key else project_name
                )

    # Convert sets to lists for JSON serialisation
    for src, info in shapefile_usage.items():
        info["users"] = sorted(info["users"])
        info["user_count"] = len(info["users"])
        info["project_count"] = len(info["projects"])

    for owner, files in user_usage.items():
        user_usage[owner] = sorted(files)

    return {
        "shapefile_usage": dict(shapefile_usage),
        "co_occurrence": {
            f"{a} <-> {b}": count
            for (a, b), count in sorted(
                co_occurrence.items(), key=lambda x: -x[1]
            )
        },
        "group_co_occurrence": {
            f"{a} <-> {b}": count
            for (a, b), count in sorted(
                group_co_occurrence.items(), key=lambda x: -x[1]
            )
        },
        "user_usage": dict(user_usage),
    }


def run_qgis_parser(projects_root: str = None):
    """
    Run the QGIS project parser across all project files.

    Each project and its layers are written to the datasprint schema
    immediately after parsing. Usage and co-occurrence tables are rebuilt
    at the end once all projects have been processed.

    output_dir is accepted for compatibility with main.py but is not used.
    """
    root = projects_root or config.QGIS_PROJECTS_ROOT

    conn = db.get_connection()
    db.ensure_schema(conn)
    logger.info("Connected to database and ensured datasprint schema exists.")

    projects = find_qgis_projects(root)
    parsed = []

    for i, proj in enumerate(projects):
        if i % 50 == 0:
            logger.info(f"Parsing project {i}/{len(projects)}")
        result = parse_project(proj)
        db.upsert_qgis_project(conn, result)
        parsed.append(result)

    logger.info(f"Parsed and wrote {len(parsed)} projects to datasprint.qgis_project/qgis_layer")

    relationships = build_relationships(parsed)
    db.write_qgis_relationships(conn, relationships)
    logger.info("Usage and co-occurrence tables written to datasprint.")

    conn.close()
    return parsed, relationships


if __name__ == "__main__":
    run_qgis_parser()
