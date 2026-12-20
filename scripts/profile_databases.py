"""Write a profile JSON file for each BIRD database.

Usage:
    uv run python scripts/profile_databases.py                 # all databases
    uv run python scripts/profile_databases.py toxicology ...  # only these
"""

from __future__ import annotations

import sys
from pathlib import Path

from analyst.catalog.profiler import write_profiles
from analyst.connectors.sql_runner import connect_readonly

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "profiles"


def main() -> None:
    with connect_readonly() as conn:
        for path in write_profiles(conn, OUT_DIR, db_ids=sys.argv[1:] or None):
            print(f"Wrote {path}")


if __name__ == "__main__":
    main()
