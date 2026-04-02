"""
convert_paths.py

Converts a Linux-path inventory file produced by shape_crawler.sh into
UNC paths suitable for the Windows-side profiler toolkit.

Strips a Linux path prefix and replaces it with a UNC prefix, flipping
forward slashes to backslashes.

Input format (tab-separated, from shape_crawler.sh):
    owner<TAB>/mnt/gisdata/projects/parcels/parcels.shp

Output format (tab-separated, ready for config.LINUX_INVENTORY_FILE):
    owner<TAB>\\\\filesrv1\\gisdata\\projects\\parcels\\parcels.shp

Usage:
    python convert_paths.py inventory.txt \\\\filesrv1\\gisdata
    python convert_paths.py inventory.txt \\\\filesrv1\\gisdata --strip /mnt/gisdata
    python convert_paths.py inventory.txt \\\\filesrv1\\gisdata --strip /mnt/gisdata --output unc_inventory.txt
"""

import argparse
import sys


def convert(linux_path: str, strip_prefix: str, unc_prefix: str) -> str:
    """
    Strip strip_prefix from linux_path and prepend unc_prefix,
    converting forward slashes to backslashes.
    """
    strip_prefix = strip_prefix.rstrip("/")
    if linux_path == strip_prefix or linux_path.startswith(strip_prefix + "/"):
        remainder = linux_path[len(strip_prefix):]
    else:
        remainder = linux_path

    return unc_prefix.rstrip("\\") + remainder.replace("/", "\\")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert a Linux-path shapefile inventory to UNC paths."
    )
    parser.add_argument("input", help="Input inventory file (from shape_crawler.sh)")
    parser.add_argument(
        "unc_prefix",
        help=r"UNC prefix to prepend, e.g. \\filesrv1\gisdata",
    )
    parser.add_argument(
        "--strip",
        default="",
        metavar="PREFIX",
        help=(
            "Linux path prefix to strip before applying the UNC prefix. "
            "If omitted the entire path is appended to the UNC prefix. "
            r"Example: /mnt/gisdata"
        ),
    )
    parser.add_argument(
        "--output",
        default=None,
        metavar="FILE",
        help="Output file (default: overwrites input file in-place)",
    )
    args = parser.parse_args()

    output_file = args.output or args.input

    skipped = 0
    converted = 0
    rows = []

    with open(args.input, encoding="utf-8", errors="replace") as f:
        for line_no, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                rows.append(line)
                continue

            parts = line.split("\t", 1)
            if len(parts) != 2:
                print(
                    f"  Warning: skipping malformed line {line_no}: {line[:80]}",
                    file=sys.stderr,
                )
                skipped += 1
                continue

            owner, linux_path = parts
            unc_path = convert(linux_path, args.strip, args.unc_prefix)
            rows.append(f"{owner}\t{unc_path}")
            converted += 1

    with open(output_file, "w", encoding="utf-8") as f:
        f.write("\n".join(rows))
        if rows:
            f.write("\n")

    print(f"Converted {converted} path(s), skipped {skipped} malformed line(s).")
    print(f"Output written to: {output_file}")

    if converted > 0:
        print()
        print("Preview (first 10 lines):")
        for row in rows[:10]:
            print(" ", row)


if __name__ == "__main__":
    main()
