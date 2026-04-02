# Shapefile Profiler Toolkit

A Python toolkit for profiling, triaging, and analysing 11,000+ ESRI shapefiles to separate important data from garbage before migrating to PostGIS.

## Overview

The toolkit runs a three-stage pipeline:

1. **Profiler** — Reads every shapefile via OGR and extracts schema, CRS, spatial extent, field value samples, and geometry hashes
2. **QGIS Parser** — Parses your collected QGIS project files to discover which shapefiles are actively used, by whom, in what combinations, and in what layer groups
3. **Analyzer** — Combines both data sources to detect duplicates, cluster related datasets, discover join keys, and assign triage scores

## Prerequisites

- **Windows** with Python 3.10+ and GDAL/OGR Python bindings (e.g. via OSGeo4W)
- Network access to the UNC paths where shapefiles are stored
- The inventory text file from your Linux file crawl
- Your collected QGIS project files

## Setup

1. Copy the `shapefile_profiler/` directory to your Windows machine
2. Edit `config.py`:
   - Set `LINUX_TO_UNC_MAPPINGS` with your path mappings
   - Set `LINUX_INVENTORY_FILE` to the text file from your Linux crawl
   - Set `QGIS_PROJECTS_ROOT` to where your QGIS projects are stored
   - Set `OUTPUT_DIR` to where you want results
3. Ensure GDAL is available: `python -c "from osgeo import ogr; print('OK')"`

## Inventory File Format

Tab-separated, one shapefile per line:

```
owner	/mnt/gisdata/projects/parcels/parcels.shp
jsmith	/mnt/gisdata/water/mains/water_mains.shp
```

Lines starting with `#` are ignored.

## QGIS Projects Directory Structure

The parser expects projects stored under a root directory organised by owner:

```
qgis_projects/
├── jsmith/
│   ├── project_a.qgs
│   └── subdir/project_b.qgz
├── mjones/
│   └── analysis.qgs
```

The first directory level under the root is treated as the owner name.

## Usage

```bash
# Run the full pipeline
python main.py

# Run individual stages
python main.py --profile-only     # Just profile shapefiles
python main.py --qgis-only        # Just parse QGIS projects
python main.py --analyze-only     # Just analyse (needs prior stages)

# Override config paths from command line
python main.py --inventory C:\data\inventory.txt --output C:\results
```

## Output Files

### From the Profiler

| File | Description |
|------|-------------|
| `profiles.csv` | One row per shapefile: schema, extent, CRS, field names, path-derived tags |
| `profiles_detail.json` | Full detail including field value samples and geometry hashes |
| `profile_errors.csv` | Files that could not be opened |

### From the QGIS Parser

| File | Description |
|------|-------------|
| `qgis_layers.csv` | Every layer in every QGIS project, with group and source info |
| `qgis_shapefile_usage.csv` | Per-shapefile: how many projects and users reference it |
| `qgis_co_occurrence.csv` | Pairs of shapefiles that appear together in projects/groups |
| `qgis_relationships.json` | Full relationship graph |

### From the Analyzer

| File | Description |
|------|-------------|
| `triage_scores.csv` | **Start here.** Every file scored and tiered: likely_important → likely_garbage |
| `duplicate_groups.json` | Groups of files with identical schemas (potential duplicates) |
| `extent_overlaps.csv` | File pairs with >80% bounding box overlap |
| `field_name_clusters.json` | Files grouped by similar (not identical) field names |
| `potential_join_keys.json` | Field names that appear across multiple schemas (candidate foreign keys) |

## Triage Tiers

The scoring system assigns tiers based on available signals:

| Tier | Meaning | Action |
|------|---------|--------|
| `likely_important` | Used in QGIS projects by multiple users | Fast-track to migration |
| `probably_important` | Used in projects or has good indicators | Route to owner for confirmation |
| `uncertain` | No strong signals either way | Needs human review |
| `probably_garbage` | Path suggests temp/test, empty, or no CRS | Flag for deprecation with grace period |
| `likely_garbage` | Multiple negative signals | Strong candidate for deletion |
| `inaccessible` | OGR could not open the file | Investigate (corrupt? permissions? not a shapefile?) |

**The scores are for prioritisation, not automation.** No file should be deleted without a human decision.

## Recommended Workflow

1. Run the full pipeline
2. Open `triage_scores.csv` — sort by tier and score
3. Review `duplicate_groups.json` — for each group, decide which copy is canonical
4. Use `qgis_shapefile_usage.csv` to identify the most critical datasets (used by many people)
5. Use `qgis_co_occurrence.csv` to understand data relationships before designing your PostGIS schema
6. Use `potential_join_keys.json` to plan foreign key relationships in PostGIS
7. Route uncertain files to their owners for a keep/archive/delete decision
8. Give owners of "likely garbage" files a 90-day grace period before removal

## Notes

- The profiler handles `.shp` files only. If your inventory includes other OGR formats, the profiler will attempt to open them but path-based filtering assumes `.shp`.
- Geometry hashing samples a subset of features for performance. For definitive duplicate confirmation, consider a full geometry comparison on flagged pairs.
- The QGIS parser handles both `.qgs` (XML) and `.qgz` (zipped) formats.
- Path matching between QGIS project sources and the inventory may not be exact if QGIS projects use relative paths, drive letters, or different UNC formats. The analyzer falls back to filename matching when exact path matching fails — review these matches manually.
- The extent overlap analysis skips CRS groups with >500 files to avoid combinatorial explosion. If you have very large CRS groups, consider pre-filtering by geometry type.
