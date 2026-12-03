"""Refresh the bundled CN song metadata from the public Bestdori indexes."""

import argparse
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.custom.utils.CatalogRefresh import BUNDLED_CATALOG, refresh_catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, help="Use songs.json and bands.json from a saved snapshot")
    args = parser.parse_args()
    rows = refresh_catalog(BUNDLED_CATALOG, source_dir=args.source_dir)
    print(f"Updated CN catalog with {len(rows)} songs")


if __name__ == "__main__":
    main()
