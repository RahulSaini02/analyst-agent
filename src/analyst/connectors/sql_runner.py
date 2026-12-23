"""Run SQL on the local Postgres through a read-only connection (T3.2)."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

import psycopg
from psycopg import errors


@dataclass(frozen=True)
class RunResult:
    rows: list[tuple] | None  # None if the query failed
    error: str | None  # None if it succeeded
    error_type: str | None  # "timeout" | "syntax" | "readonly_violation" | "db_error"
    latency_s: float
    columns: list[str] | None = None  # result column names, None if the query failed


def connect_readonly() -> psycopg.Connection:
    """Open one read-only connection. Reuse it for many queries."""
    conn = psycopg.connect(
        host=os.getenv("PGHOST", "127.0.0.1"),
        port=os.getenv("PGPORT", "5433"),  # host-side port from compose.yaml
        user=os.getenv("PGUSER", "postgres"),
        password=os.getenv("PGPASSWORD", "postgres"),
        dbname="bird_mini_dev",
        options="-c default_transaction_read_only=on",
    )
    conn.read_only = True
    return conn


def run_sql(conn: psycopg.Connection, sql: str, timeout_ms: int = 30_000) -> RunResult:
    """Run one query and return rows or a categorized error, never raise."""
    start = time.perf_counter()
    rows, error, error_type, columns = None, None, None, None
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            cur.execute(sql)  # no params, so % in LIKE '%x%' is left alone
            rows = cur.fetchall()
            columns = [d.name for d in cur.description] if cur.description else []
    except errors.QueryCanceled as e:  # must come before OperationalError
        error, error_type = str(e), "timeout"
    except errors.ReadOnlySqlTransaction as e:
        error, error_type = str(e), "readonly_violation"
    except errors.SyntaxError as e:
        error, error_type = str(e), "syntax"
    except psycopg.Error as e:
        error, error_type = f"[{e.sqlstate}] {e}", "db_error"
    finally:
        conn.rollback()  # clears a failed transaction so the next query can run
    return RunResult(rows, error, error_type, time.perf_counter() - start, columns)
