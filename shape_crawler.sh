#!/bin/bash

# shape_crawler.sh
# Recursively searches for .shp files and outputs them with their owners
# Output format: owner /path/to/file.shp

# Check if directory argument is provided
if [ $# -eq 0 ]; then
    echo "Usage: $0 <directory> [output_file]"
    echo "Example: $0 /path/arcshp shape_files.txt"
    exit 1
fi

SEARCH_DIR="$1"
OUTPUT_FILE="${2:-shape_files.txt}"

# Check if search directory exists
if [ ! -d "$SEARCH_DIR" ]; then
    echo "Error: Directory '$SEARCH_DIR' does not exist"
    exit 1
fi

echo "Searching for shapefiles in: $SEARCH_DIR"
echo "Output will be written to: $OUTPUT_FILE"
echo ""

# Find all .shp files and write tab-separated owner<TAB>path lines.
# -print0 / read -d '' handles paths with spaces correctly.
find "$SEARCH_DIR" -type f -name "*.shp" -print0 \
  | while IFS= read -r -d '' f; do
      printf '%s\t%s\n' "$(stat -c '%U' "$f" 2>/dev/null || echo 'unknown')" "$f"
    done > "$OUTPUT_FILE"

# Count results
FILE_COUNT=$(wc -l < "$OUTPUT_FILE")
echo "Found $FILE_COUNT shape files"
echo "Results written to: $OUTPUT_FILE"

# Show first few lines as preview
if [ $FILE_COUNT -gt 0 ]; then
    echo ""
    echo "Preview (first 10 lines):"
    head -n 10 "$OUTPUT_FILE"
fi
