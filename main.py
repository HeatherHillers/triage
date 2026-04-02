"""
Shapefile Profiler Toolkit — Main Orchestrator

Run the full pipeline:
  1. Profile all shapefiles (schema, extent, field samples)
  2. Parse QGIS project files (layer usage, groups, relationships)
  3. Analyse (duplicates, clusters, join keys, triage scoring)

Usage:
  python main.py                  # Run full pipeline
  python main.py --profile-only   # Only profile shapefiles
  python main.py --qgis-only      # Only parse QGIS projects
  python main.py --analyze-only   # Only run analysis (requires prior profile + qgis runs)

Edit config.py before running to set your paths and mappings.
"""

import argparse
import sys
import time
import os

import config
from utils import logger


def main():
    parser = argparse.ArgumentParser(
        description="Shapefile Profiler Toolkit — inventory, profile, and triage 11,000 shapefiles."
    )
    parser.add_argument(
        "--profile-only",
        action="store_true",
        help="Only run the shapefile profiler",
    )
    parser.add_argument(
        "--qgis-only",
        action="store_true",
        help="Only run the QGIS project parser",
    )
    parser.add_argument(
        "--analyze-only",
        action="store_true",
        help="Only run the analysis (requires prior profiler and QGIS parser output)",
    )
    parser.add_argument(
        "--inventory",
        type=str,
        default=None,
        help=f"Path to inventory file (default: {config.LINUX_INVENTORY_FILE})",
    )
    parser.add_argument(
        "--qgis-root",
        type=str,
        default=None,
        help=f"Path to QGIS projects root (default: {config.QGIS_PROJECTS_ROOT})",
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help=f"Output directory (default: {config.OUTPUT_DIR})",
    )
    args = parser.parse_args()

    out_dir = args.output or config.OUTPUT_DIR
    os.makedirs(out_dir, exist_ok=True)

    run_all = not (args.profile_only or args.qgis_only or args.analyze_only)

    logger.info("=" * 60)
    logger.info("SHAPEFILE PROFILER TOOLKIT")
    logger.info("=" * 60)

    total_start = time.time()

    # ---- Step 1: Profile shapefiles ----
    if run_all or args.profile_only:
        logger.info("")
        logger.info("STEP 1: Profiling shapefiles...")
        logger.info("-" * 40)
        from profiler import run_profiler

        start = time.time()
        run_profiler(inventory_file=args.inventory)
        elapsed = time.time() - start
        logger.info(f"Profiling completed in {elapsed:.1f}s")

    # ---- Step 2: Parse QGIS projects ----
    if run_all or args.qgis_only:
        logger.info("")
        logger.info("STEP 2: Parsing QGIS project files...")
        logger.info("-" * 40)
        from qgis_parser import run_qgis_parser

        start = time.time()
        run_qgis_parser(projects_root=args.qgis_root)
        elapsed = time.time() - start
        logger.info(f"QGIS parsing completed in {elapsed:.1f}s")

    # ---- Step 3: Analyse ----
    if run_all or args.analyze_only:
        logger.info("")
        logger.info("STEP 3: Running analysis...")
        logger.info("-" * 40)
        from analyzer import run_analysis

        start = time.time()
        run_analysis(output_dir=out_dir)
        elapsed = time.time() - start
        logger.info(f"Analysis completed in {elapsed:.1f}s")

    total_elapsed = time.time() - total_start
    logger.info("")
    logger.info("=" * 60)
    logger.info(f"ALL DONE — Total time: {total_elapsed:.1f}s")
    logger.info(f"Output directory: {out_dir}")
    logger.info("=" * 60)
    logger.info("")
    logger.info("Output files:")
    if os.path.isdir(out_dir):
        for fname in sorted(os.listdir(out_dir)):
            fpath = os.path.join(out_dir, fname)
            size_mb = os.path.getsize(fpath) / (1024 * 1024)
            logger.info(f"  {fname:40s}  ({size_mb:.2f} MB)")


if __name__ == "__main__":
    main()
