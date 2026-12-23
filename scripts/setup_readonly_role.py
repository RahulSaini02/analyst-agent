"""Create the read-only database role the agent uses (T15.1). Run once: make readonly-role

What it does, as the admin user (PGUSER/PGPASSWORD, default postgres from compose.yaml):
  1. creates or updates the role analyst_ro: LOGIN, no superuser, no create rights
  2. gives it a new random password, written only to data/app/readonly.env (git-ignored, mode 600)
     and never printed; the connector reads that file (connectors/sql_runner.py)
  3. grants CONNECT on bird_mini_dev and SELECT on every table in schema public, also for tables
     loaded later, and nothing else
  4. sets role defaults: read-only transactions and a 60 second statement timeout
  5. checks the result: the role can SELECT, and the database refuses its writes on privilege,
     even with the read-only transaction switched off. The write probes cannot change data:
     the INSERT selects zero rows and every probe runs in a transaction that is rolled back.

Rerunning it rotates the password and re-applies the grants.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

import psycopg
from psycopg import errors, sql

ROOT = Path(__file__).parents[1]
ENV_FILE = ROOT / "data/app/readonly.env"
ROLE = "analyst_ro"
DB = "bird_mini_dev"


def admin_connect(dbname: str = DB) -> psycopg.Connection:
  return psycopg.connect(
    host=os.getenv("PGHOST", "127.0.0.1"),
    port=os.getenv("PGPORT", "5433"),
    user=os.getenv("PGUSER", "postgres"),
    password=os.getenv("PGPASSWORD", "postgres"),
    dbname=dbname,
    autocommit=True,
  )


def create_role(password: str) -> None:
  with admin_connect() as conn, conn.cursor() as cur:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,))
    if cur.fetchone() is None:
      cur.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(ROLE)))
    role = sql.Identifier(ROLE)
    cur.execute(
      sql.SQL(
        "ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
        "NOBYPASSRLS PASSWORD {}"
      ).format(role, sql.Literal(password))
    )
    for setting, value in (
      ("default_transaction_read_only", "on"),
      ("statement_timeout", "60s"),
      ("idle_in_transaction_session_timeout", "60s"),
    ):
      cur.execute(
        sql.SQL("ALTER ROLE {} SET {} = {}").format(
          role, sql.Identifier(setting), sql.Literal(value)
        )
      )
    database = sql.Identifier(DB)
    cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM {}").format(database, role))
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role))
    cur.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    cur.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA public TO {}").format(role))
    cur.execute(
      sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO {}").format(role)
    )


def write_env(password: str) -> None:
  ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
  ENV_FILE.write_text(
    "# Written by scripts/setup_readonly_role.py. Git-ignored. Do not commit or share.\n"
    f"PG_RO_USER={ROLE}\nPG_RO_PASSWORD={password}\n",
    encoding="utf-8",
  )
  ENV_FILE.chmod(0o600)


def verify(password: str) -> list[str]:
  """Return the failed checks (empty when the role is correctly read-only)."""
  failures = []
  conn = psycopg.connect(
    host=os.getenv("PGHOST", "127.0.0.1"),
    port=os.getenv("PGPORT", "5433"),
    user=ROLE,
    password=password,
    dbname=DB,
    options="-c default_transaction_read_only=off",  # test the privileges, not the flag
  )
  try:
    with conn.cursor() as cur:
      cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' ORDER BY table_name LIMIT 1"
      )
      row = cur.fetchone()
      if row is None:
        return ["the role sees no tables in schema public"]
      table = sql.Identifier(row[0])
      cur.execute(sql.SQL("SELECT count(*) FROM {}").format(table))
    conn.rollback()
    probes = {
      "insert": sql.SQL("INSERT INTO {} SELECT * FROM {} WHERE false").format(table, table),
      "create table": sql.SQL("CREATE TABLE analyst_ro_probe (x int)"),
    }
    for name, statement in probes.items():
      try:
        with conn.cursor() as cur:
          cur.execute(statement)
        failures.append(f"{name} was allowed")
      except errors.InsufficientPrivilege:
        pass
      finally:
        conn.rollback()  # whatever happened, nothing is kept
  finally:
    conn.close()
  return failures


def main() -> None:
  password = secrets.token_urlsafe(24)
  create_role(password)
  write_env(password)
  failures = verify(password)
  if failures:
    print("read-only role check FAILED: " + "; ".join(failures))
    sys.exit(1)
  print(f"role {ROLE} ready: SELECT works, writes are refused on privilege.")
  print(f"credentials written to {ENV_FILE.relative_to(ROOT)} (git-ignored, mode 600)")


if __name__ == "__main__":
  main()
