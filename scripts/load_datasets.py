"""Load BIRD Mini-Dev PostgreSQL dump into a local Postgres database.

Usage:
    uv run python scripts/load_datasets.py           # load (skips if already loaded)
    uv run python scripts/load_datasets.py --force   # drop and reload
    uv run python scripts/load_datasets.py --verify  # row-count check only
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import psycopg

REPO_ROOT   = Path(__file__).resolve().parent.parent
DATA_DIR    = REPO_ROOT / "data"
ZIP_PATH    = DATA_DIR / "minidev_0703.zip"
EXTRACT_DIR = DATA_DIR / "minidev"
PG_SQL_PATH = EXTRACT_DIR / "MINIDEV_postgresql" / "BIRD_dev.sql"
TABLES_JSON = EXTRACT_DIR / "MINIDEV" / "dev_tables.json"

PG_HOST = os.getenv("PGHOST", "127.0.0.1")
PG_PORT = os.getenv("PGPORT", "5433")
PG_USER = os.getenv("PGUSER", "postgres")
PG_PASS = os.getenv("PGPASSWORD", "postgres")
PG_DB   = "bird_mini_dev"

# matches any "ALTER <object> <name> OWNER TO <role>;" line
OWNER_LINE_RE = re.compile(r"^ALTER\s+\S+\s+.*\s+OWNER\s+TO\s+", re.IGNORECASE)


def admin_dsn() -> str:
    return f"host={PG_HOST} port={PG_PORT} user={PG_USER} password={PG_PASS} dbname=postgres"


def target_dsn() -> str:
    return f"host={PG_HOST} port={PG_PORT} user={PG_USER} password={PG_PASS} dbname={PG_DB}"


def extract_zip() -> None:
    if EXTRACT_DIR.exists():
        print("Already extracted.")
        return
    if not ZIP_PATH.exists():
        sys.exit(f"ZIP not found: {ZIP_PATH}\nPlace minidev_0703.zip inside data/.")
    print("Extracting zip...")
    with zipfile.ZipFile(ZIP_PATH) as z:
        z.extractall(DATA_DIR)
    print("Extracted.")


def list_databases() -> dict[str, list[str]]:
    """Return {db_id: [table_names]} from dev_tables.json."""
    with TABLES_JSON.open() as f:
        return {db["db_id"]: db["table_names_original"] for db in json.load(f)}


def db_exists() -> bool:
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        return bool(
            conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (PG_DB,)).fetchone()
        )


def create_db() -> None:
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{PG_DB}"')
    print(f"Created database '{PG_DB}'.")


def drop_db() -> None:
    with psycopg.connect(admin_dsn(), autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{PG_DB}"')
    print(f"Dropped database '{PG_DB}'.")


def load_dump() -> None:
    """Stream the SQL dump to psql, skipping OWNER TO lines."""
    if not PG_SQL_PATH.exists():
        sys.exit(f"SQL dump not found: {PG_SQL_PATH}")
    print(f"Loading {PG_SQL_PATH.name} (may take 2-5 minutes)...")
    env = os.environ.copy()
    env["PGPASSWORD"] = PG_PASS

    psql = subprocess.Popen(
        ["psql", "-h", PG_HOST, "-p", PG_PORT, "-U", PG_USER, "-d", PG_DB,
         "-v", "ON_ERROR_STOP=1"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env=env,
    )

    with PG_SQL_PATH.open("rb") as f:
        for raw_line in f:
            if not OWNER_LINE_RE.match(raw_line.decode("utf-8", errors="replace")):
                psql.stdin.write(raw_line)

    psql.stdin.close()
    stderr = psql.stderr.read()
    psql.wait()

    if psql.returncode != 0:
        print("Load failed:")
        print(stderr.decode()[:2000])
        sys.exit(1)
    print("Load complete.")


def verify_row_counts() -> bool:
    """Print COUNT(*) for one sample table per database. Returns True if all pass."""
    db_table_map = list_databases()
    print(f"\n{'Database':<35} {'Sample table':<30} {'Rows':>10}")
    print("-" * 77)
    all_ok = True
    # autocommit so a single failure doesn't abort the whole transaction block
    with psycopg.connect(target_dsn(), autocommit=True) as conn:
        for db_name, tables in db_table_map.items():
            sample = tables[0]
            # the dump uses unquoted identifiers, so Postgres lowercases them;
            # look up the actual stored name to handle mixed-case entries in dev_tables.json
            row = conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND lower(table_name) = lower(%s)",
                (sample,),
            ).fetchone()
            if row is None:
                print(f"{db_name:<35} {sample:<30} ERROR: table not found")
                all_ok = False
                continue
            actual_name = row[0]
            count = conn.execute(f'SELECT COUNT(*) FROM "{actual_name}"').fetchone()[0]
            print(f"{db_name:<35} {actual_name:<30} {count:>10,}")
    return all_ok


def main() -> None:
    parser = argparse.ArgumentParser(description="Load BIRD Mini-Dev into Postgres.")
    parser.add_argument("--force",  action="store_true", help="Drop and reload even if DB exists.")
    parser.add_argument("--verify", action="store_true", help="Row-count check only, no load.")
    args = parser.parse_args()

    if args.verify:
        ok = verify_row_counts()
        sys.exit(0 if ok else 1)

    extract_zip()

    if db_exists():
        if args.force:
            drop_db()
        else:
            print(f"Database '{PG_DB}' already exists. Use --force to reload.")
            verify_row_counts()
            return

    create_db()
    load_dump()
    if not verify_row_counts():
        sys.exit("Verification failed after load.")


if __name__ == "__main__":
    main()
