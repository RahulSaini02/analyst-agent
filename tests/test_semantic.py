import json

import pytest
import yaml

from analyst.semantic.draft import (
    build_user_message,
    foreign_key_joins,
    parse_draft,
    to_yaml,
)
from analyst.semantic.model import Table

PROFILE = {
    "db_id": "toxicology",
    "tables": {
        "bond": [
            {
                "column": "bond_type",
                "type": "text",
                "row_count": 10,
                "distinct_count": 2,
                "null_rate": 0.0,
                "top_values": [["-", 8], ["=", 2]],
                "samples": ["=", "-"],
                "flags": [{"flag": "placeholder_nulls", "values": {"-": 8}}],
            }
        ]
    },
}


def reply(columns):
    return json.dumps({"description": "Bonds", "confidence": "high", "columns": columns})


GOOD = {"bond_type": {"description": "Type", "values": {"-": "single"}, "confidence": "high"}}


def test_parse_draft_drops_values_the_model_was_not_shown():
    columns = {"bond_type": {**GOOD["bond_type"], "values": {"-": "single", "#": "triple"}}}
    table = parse_draft(reply(columns), PROFILE, "bond", [])
    assert table.columns["bond_type"].values == {"-": "single"}


@pytest.mark.parametrize(
    "text",
    [
        "no json",
        reply({}),
        reply({**GOOD, "extra": GOOD["bond_type"]}),
        reply({"bond_type": {"description": "Type", "confidence": "certain"}}),
    ],
)
def test_parse_draft_rejects_bad_replies(text):
    with pytest.raises(ValueError):
        parse_draft(text, PROFILE, "bond", [])


def test_foreign_key_joins_and_yaml_round_trip():
    entry = {
        "table_names_original": ["bond", "molecule"],
        "column_names_original": [[-1, "*"], [0, "molecule_id"], [1, "molecule_id"]],
        "foreign_keys": [[1, 2]],
    }
    joins = foreign_key_joins(entry, "bond")
    assert [(j.column, j.references) for j in joins] == [("molecule_id", "molecule.molecule_id")]
    assert foreign_key_joins(entry, "molecule") == []

    table = parse_draft(reply(GOOD), PROFILE, "bond", joins)
    text = to_yaml(table)
    assert Table(**yaml.safe_load(text)) == table
    assert "source: llm_draft" in text and "source: schema" in text


def test_user_message_wraps_database_values_as_data():
    message = build_user_message(PROFILE, "bond")
    assert "<profile>" in message and '"-"' in message
