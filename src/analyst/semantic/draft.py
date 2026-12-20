"""Draft one table's semantic layer entry from its profile (T8.2 to T8.4)."""

from __future__ import annotations

import json
import re

import yaml

from analyst.semantic.model import Column, Join, Metric, Table

PROMPT_VERSION = "semantic_draft_v1"
VALUE_CHARS = 60


def profiled_values(column: dict) -> set[str]:
    """Every stored value of one column that the model is shown."""
    shown = [value for value, _ in column["top_values"]] + column["samples"]
    for flag in column["flags"]:
        shown.extend(flag.get("values", {}))
    return {value[:VALUE_CHARS] for value in shown}


def build_user_message(profile: dict, table: str) -> str:
    others = {name: [c["column"] for c in cols] for name, cols in profile["tables"].items()}
    columns = [
        {
            "column": c["column"],
            "type": c["type"],
            "distinct": c["distinct_count"],
            "null_rate": c["null_rate"],
            "top_values": [[value[:VALUE_CHARS], n] for value, n in c["top_values"]],
            "samples": [value[:VALUE_CHARS] for value in c["samples"]],
            "flags": [{k: v for k, v in f.items() if k != "examples"} for f in c["flags"]],
        }
        for c in profile["tables"][table]
    ]
    rows = profile["tables"][table][0]["row_count"]
    return (
        f"Database: {profile['db_id']}\nTable to document: {table} ({rows} rows)\n\n"
        f"<other_tables>{json.dumps(others, ensure_ascii=False)}</other_tables>\n\n"
        f"<profile>{json.dumps(columns, ensure_ascii=False)}</profile>"
    )


def foreign_key_joins(entry: dict, table: str) -> list[Join]:
    """Joins starting at this table, from the schema's foreign keys (not from the model)."""
    tables = [t.lower() for t in entry["table_names_original"]]
    columns = entry["column_names_original"]
    joins = []
    for src, dst in entry["foreign_keys"]:
        (src_table, src_column), (dst_table, dst_column) = columns[src], columns[dst]
        if tables[src_table] == table.lower():
            joins.append(
                Join(
                    column=src_column.lower(),
                    references=f"{tables[dst_table]}.{dst_column.lower()}",
                    confidence="high",
                )
            )
    return joins


def parse_draft(text: str, profile: dict, table: str, joins: list[Join]) -> Table:
    """Validate the model's JSON against the profile. Raises ValueError if it does not fit."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no JSON object in the reply")
    raw = json.loads(match.group(0))

    profiled = {c["column"]: c for c in profile["tables"][table]}
    drafted = raw.get("columns", {})
    if set(drafted) != set(profiled):
        missing, unknown = set(profiled) - set(drafted), set(drafted) - set(profiled)
        raise ValueError(f"columns differ: missing {sorted(missing)}, unknown {sorted(unknown)}")

    columns = {}
    for name, info in profiled.items():  # keep the database's column order
        column = Column(**{**drafted[name], "source": "llm_draft"})
        shown = profiled_values(info)
        column.values = {v: meaning for v, meaning in column.values.items() if v in shown}
        columns[name] = column

    return Table(
        database=profile["db_id"],
        table=table,
        description=raw["description"],
        confidence=raw["confidence"],
        columns=columns,
        joins=joins,
        metrics=[Metric(**{**m, "source": "llm_draft"}) for m in raw.get("metrics", [])],
    )


def to_yaml(table: Table) -> str:
    data = table.model_dump(exclude_defaults=True)
    data["source"] = table.source  # keep it visible so a reviewer can flip it
    for entry in [*data["columns"].values(), *data.get("joins", []), *data.get("metrics", [])]:
        entry.setdefault("source", "llm_draft" if "references" not in entry else "schema")
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
