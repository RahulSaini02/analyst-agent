"""Run SQL on the local Postgres through a read-only connection (T3.2, T15.1, T15.3).

Agent queries use the analyst_ro role when it is set up (scripts/setup_readonly_role.py): it can
only SELECT, so the database itself refuses writes whatever the SQL says. Its credentials come
from PG_RO_USER and PG_RO_PASSWORD, or from the git-ignored file data/app/readonly.env that the
setup script writes. Without them the connection falls back to PGUSER (the admin user) with a
read-only transaction, which blocks ordinary writes but is not a privilege boundary.

Every query gets a statement timeout, and run_sql can cap the rows it fetches.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import errors

READONLY_ENV = Path(__file__).resolve().parents[3] / "data/app/readonly.env"


@dataclass(frozen=True)
class RunResult:
    rows: list[tuple] | None  # None if the query failed
    error: str | None  # None if it succeeded
    error_type: str | None  # "timeout" | "syntax" | "readonly_violation" | "db_error"
    latency_s: float
    columns: list[str] | None = None  # result column names, None if the query failed
    truncated: bool = False  # True when max_rows cut the result


def readonly_credentials(path: Path = READONLY_ENV) -> tuple[str, str] | None:
    """(user, password) of the read-only role, from the environment or the setup file."""
    user, password = os.getenv("PG_RO_USER"), os.getenv("PG_RO_PASSWORD")
    if user and password:
        return user, password
    if path.exists():
        values = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip()
        if values.get("PG_RO_USER") and values.get("PG_RO_PASSWORD"):
            return values["PG_RO_USER"], values["PG_RO_PASSWORD"]
    return None


def connect_readonly() -> psycopg.Connection:
    """Open one read-only connection. Reuse it for many queries."""
    credentials = readonly_credentials()
    user, password = credentials or (
        os.getenv("PGUSER", "postgres"),
        os.getenv("PGPASSWORD", "postgres"),
    )
    conn = psycopg.connect(
        host=os.getenv("PGHOST", "127.0.0.1"),
        port=os.getenv("PGPORT", "5433"),  # host-side port from compose.yaml
        user=user,
        password=password,
        dbname="bird_mini_dev",
        options="-c default_transaction_read_only=on",
    )
    conn.read_only = True
    return conn


def run_sql(
    conn: psycopg.Connection,
    sql: str,
    timeout_ms: int = 30_000,
    max_rows: int | None = None,
) -> RunResult:
    """Run one query and return rows or a categorized error, never raise.

    max_rows, when set, fetches at most that many rows and marks the result truncated.
    """
    start = time.perf_counter()
    rows, error, error_type, columns, truncated = None, None, None, None, False
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            cur.execute(sql)  # no params, so % in LIKE '%x%' is left alone
            if max_rows is None:
                rows = cur.fetchall()
            else:
                rows = cur.fetchmany(max_rows + 1)
                truncated = len(rows) > max_rows
                rows = rows[:max_rows]
            columns = [d.name for d in cur.description] if cur.description else []
    except errors.QueryCanceled as e:  # must come before OperationalError
        error, error_type = str(e), "timeout"
    except (errors.ReadOnlySqlTransaction, errors.InsufficientPrivilege) as e:
        error, error_type = str(e), "readonly_violation"
    except errors.SyntaxError as e:
        error, error_type = str(e), "syntax"
    except psycopg.Error as e:
        error, error_type = f"[{e.sqlstate}] {e}", "db_error"
    finally:
        conn.rollback()  # clears a failed transaction so the next query can run
    return RunResult(rows, error, error_type, time.perf_counter() - start, columns, truncated)
