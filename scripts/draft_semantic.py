"""Draft semantic_layer/<db>/<table>.yaml for the tuning databases (T8). Calls the API.

Usage:
    uv run python -m scripts.draft_semantic                  # all tuning databases
    uv run python -m scripts.draft_semantic toxicology       # only these

Existing files are never overwritten, so reviewed edits are safe. Delete a file to redraft it.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from anthropic import Anthropic

from analyst.catalog.schema_text import load_db_entry
from analyst.connectors.sql_runner import connect_readonly
from analyst.llm.baseline import load_system_prompt
from analyst.llm.client import AnthropicClient, load_api_key
from analyst.semantic.draft import (
    PROMPT_VERSION,
    build_user_message,
    foreign_key_joins,
    parse_draft,
    to_yaml,
)
from evals.runners.split import load_split

ROOT = Path(__file__).resolve().parent.parent
MODEL = "claude-sonnet-5-5"


def draft_one(client, system, profile, table):
    user = build_user_message(profile, table)
    joins = foreign_key_joins(load_db_entry(profile["db_id"]), table)
    used_in = used_out = 0
    for attempt in (1, 2):
        c = client.complete(system, user)
        used_in, used_out = used_in + c.input_tokens, used_out + c.output_tokens
        try:
            return parse_draft(c.text, profile, table, joins), used_in, used_out
        except (ValueError, KeyError, TypeError) as error:
            if attempt == 2:
                reason = f"{error} (stop_reason={c.stop_reason})"
                return reason, used_in, used_out


def drop_broken_metrics(conn, drafted) -> None:
    """Keep only metrics Postgres can plan. EXPLAIN does not run the query."""
    good = []
    for metric in drafted.metrics:
        sql = metric.sql.strip().rstrip(";")
        try:
            if not sql.lower().startswith("select") or ";" in sql:
                raise psycopg.Error("not a single SELECT")
            # % would be read as a placeholder only if parameters were passed; none are
            conn.execute("EXPLAIN " + sql)
            good.append(metric)
        except psycopg.Error as error:
            first_line = str(error).splitlines()[0]
            print(f"  dropped metric {drafted.table}.{metric.name}: {first_line}")
        finally:
            conn.rollback()
    drafted.metrics = good


def main() -> None:
    tuning = load_split().tuning
    db_ids = sys.argv[1:] or tuning
    if blocked := sorted(set(db_ids) - set(tuning)):
        raise SystemExit(f"not tuning databases: {blocked}")

    jobs = []
    for db_id in db_ids:
        profile = json.loads((ROOT / "data/profiles" / f"{db_id}.json").read_text())
        for table in profile["tables"]:
            path = ROOT / "semantic_layer" / db_id / f"{table}.yaml"
            if not path.exists():
                jobs.append((profile, table, path))

    client = AnthropicClient(
        model=MODEL,
        max_tokens=20_000,
        client=Anthropic(api_key=load_api_key(), max_retries=3, timeout=400),
    )
    system = load_system_prompt(PROMPT_VERSION)
    total_in = total_out = 0
    failed = []
    with connect_readonly() as conn, ThreadPoolExecutor(max_workers=4) as pool:
        futures = [(pool.submit(draft_one, client, system, p, t), t, path) for p, t, path in jobs]
        for future, table, path in futures:
            try:
                result, used_in, used_out = future.result()
            except Exception as error:  # one bad table must not lose the others
                failed.append(f"{path.parent.name}.{table}: {error}")
                continue
            total_in, total_out = total_in + used_in, total_out + used_out
            if isinstance(result, str):
                failed.append(f"{path.parent.name}.{table}: {result}")
                continue
            drop_broken_metrics(conn, result)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(to_yaml(result))
            print(f"wrote {path.relative_to(ROOT)}", flush=True)

    cost = (total_in * 2 + total_out * 10) / 1_000_000
    done = len(jobs) - len(failed)
    print(f"\n{done}/{len(jobs)} tables, {total_in} in, {total_out} out, ${cost:.2f}")
    for line in failed:
        print("FAILED", line)


if __name__ == "__main__":
    main()
