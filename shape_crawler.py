"""
shape_crawler.py

Recursively searches for .shp files and writes a tab-separated inventory
file for the shapefile profiler toolkit:

    owner<TAB>/path/to/file.shp

On Linux/macOS the file's owning OS user is resolved automatically via the
pwd module. On Windows (e.g. crawling a UNC share) that information is not
available, so --owner is used instead.

Usage:
    # Linux — owner resolved automatically
    python shape_crawler.py /mnt/gisdata

    # Windows UNC — pass a meaningful owner label for the share
    python shape_crawler.py \\\\fileserver\\gisdata --owner gisdata

    # Either platform — override output file
    python shape_crawler.py /mnt/gisdata --output /tmp/inventory.txt
"""

import argparse
import os
import sys


def resolve_owner(path: str, fallback: str) -> str:
    """Return the owning username of a file, or fallback if unavailable."""
    try:
        import pwd
        return pwd.getpwuid(os.stat(path).st_uid).pw_name
    except (ImportError, KeyError, OSError):
        return fallback


def crawl(search_path: str, output_file: str, owner_fallback: str) -> None:
    if not os.path.isdir(search_path):
        print(f"Error: '{search_path}' does not exist or is not a directory.",
              file=sys.stderr)
        sys.exit(1)

    print(f"Searching for shapefiles in: {search_path}")
    print(f"Output will be written to:   {output_file}")
    print()

    count = 0

    with open(output_file, "w", encoding="utf-8") as out:
        for dirpath, dirnames, filenames in os.walk(search_path,
                                                     onerror=_log_error):
            dirnames.sort()   # reproducible traversal order
            for fname in sorted(filenames):
                if fname.lower().endswith(".shp"):
                    full_path = os.path.join(dirpath, fname)
                    owner = resolve_owner(full_path, owner_fallback)
                    out.write(f"{owner}\t{full_path}\n")
                    count += 1
                    if count % 500 == 0:
                        print(f"  ... {count} files so far")

    print(f"Found {count} shapefile(s).")
    print(f"Results written to: {output_file}")

    if count > 0:
        print()
        print("Preview (first 10 lines):")
        with open(output_file, encoding="utf-8") as f:
            for i, line in enumerate(f):
                if i >= 10:
                    break
                print(" ", line, end="")


def _log_error(err: OSError) -> None:
    print(f"  Warning: cannot read '{err.filename}': {err.strerror}",
          file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Crawl a directory tree for .shp files and write a "
            "tab-separated inventory for the shapefile profiler toolkit."
        )
    )
    parser.add_argument("search_path", help="Root directory to search")
    parser.add_argument(
        "--output", default="shape_files.txt",
        help="Output file path (default: shape_files.txt)"
    )
    parser.add_argument(
        "--owner", default="unknown",
        help=(
            "Owner label written to every row. On Linux the real file owner "
            "is used automatically and this flag is only a fallback. On "
            "Windows, set this to a meaningful label such as the share name "
            "or responsible team (default: unknown)."
        )
    )
    args = parser.parse_args()
    crawl(args.search_path, args.output, args.owner)


if __name__ == "__main__":
    main()
