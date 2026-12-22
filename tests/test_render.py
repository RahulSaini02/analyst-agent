"""Tests for the semantic layer renderer (T10.1). Synthetic fixtures only, never real layer data."""

from pathlib import Path

import pytest
import yaml

from analyst.semantic.model import Table
from analyst.semantic.render import SEMANTIC_LAYER_DIR, render_layer, render_table


def table_dict(name: str = "loan", **overrides) -> dict:
  data = {
    "database": "shop",
    "table": name,
    "description": "One row per\n  loan.",
    "confidence": "high",
    "source": "human_approved",
    "columns": {
      "loan_id": {
        "description": "Primary key.",
        "confidence": "high",
        "source": "human_approved",
      },
      "status": {
        "description": "Repayment status.",
        "values": {"A": "finished", "B": "not paid"},
        "notes": "Meanings come\n  from docs.",
        "confidence": "high",
        "source": "human_approved",
      },
    },
    "joins": [
      {
        "column": "account_id",
        "references": "account.account_id",
        "confidence": "high",
        "source": "schema",
      }
    ],
  }
  data.update(overrides)
  return data


def write_table(layer: Path, db: str, data: dict) -> None:
  folder = layer / db
  folder.mkdir(parents=True, exist_ok=True)
  (folder / f"{data['table']}.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")


def test_render_table_exact_output():
  expected = (
    "TABLE loan: One row per loan.\n"
    "  loan_id: Primary key.\n"
    "  status: Repayment status. Note: Meanings come from docs.\n"
    "    values: 'A' = finished; 'B' = not paid\n"
    "  JOIN account_id -> account.account_id"
  )
  assert render_table(Table.model_validate(table_dict())) == expected


def test_rejected_column_join_and_table_are_skipped(tmp_path):
  data = table_dict()
  data["columns"]["status"]["source"] = "human_rejected"
  data["joins"][0]["source"] = "human_rejected"
  text = render_table(Table.model_validate(data))
  assert "status" not in text
  assert "JOIN" not in text
  assert "loan_id" in text

  write_table(tmp_path, "shop", table_dict("loan"))
  write_table(tmp_path, "shop", table_dict("old_table", source="human_rejected"))
  layer = render_layer("shop", tmp_path)
  assert "TABLE loan" in layer
  assert "old_table" not in layer


def test_empty_values_and_notes_add_no_lines():
  data = table_dict(joins=[])
  data["columns"] = {
    "loan_id": {"description": "Primary key.", "confidence": "high", "source": "human_approved"}
  }
  text = render_table(Table.model_validate(data))
  assert text == "TABLE loan: One row per loan.\n  loan_id: Primary key."


def test_output_is_deterministic_sorted_and_has_no_trailing_whitespace(tmp_path):
  for name in ["zebra", "apple", "mango"]:
    write_table(tmp_path, "shop", table_dict(name))
  first = render_layer("shop", tmp_path)
  assert first == render_layer("shop", tmp_path)
  assert first.index("TABLE apple") < first.index("TABLE mango") < first.index("TABLE zebra")
  assert first == first.rstrip()
  assert "\n\n\n" not in first


def test_missing_database_folder_raises(tmp_path):
  with pytest.raises(FileNotFoundError):
    render_layer("nope", tmp_path)


def test_folder_without_yaml_raises(tmp_path):
  (tmp_path / "shop").mkdir()
  (tmp_path / "shop" / ".DS_Store").write_text("junk")
  with pytest.raises(FileNotFoundError):
    render_layer("shop", tmp_path)


def test_non_yaml_files_are_ignored(tmp_path):
  write_table(tmp_path, "shop", table_dict("loan"))
  (tmp_path / "shop" / ".DS_Store").write_text("junk")
  assert render_layer("shop", tmp_path).startswith("TABLE loan")


def test_numeric_looking_value_keys_render_quoted():
  data = table_dict()
  data["columns"]["status"]["values"] = {"0": "no", "1": "yes"}
  assert "'0' = no; '1' = yes" in render_table(Table.model_validate(data))


def test_layer_dir_argument_is_used_not_the_default(tmp_path):
  write_table(tmp_path, "shop", table_dict("only_here"))
  assert "only_here" in render_layer("shop", tmp_path)
  assert not (SEMANTIC_LAYER_DIR / "shop").exists()


def test_names_are_quoted_like_the_schema_prompt():
  data = table_dict("order", joins=[])
  data["columns"] = {
    "Free Meal Count (K-12)": {
      "description": "Count.",
      "confidence": "high",
      "source": "human_approved",
    },
    "user": {"description": "Reserved word.", "confidence": "high", "source": "human_approved"},
    "plain": {"description": "Plain.", "confidence": "high", "source": "human_approved"},
  }
  data["joins"] = [
    {
      "column": "Free Meal Count (K-12)",
      "references": "Account.Id",
      "confidence": "high",
      "source": "schema",
    }
  ]
  text = render_table(Table.model_validate(data))
  assert text.startswith('TABLE "order": ')
  assert '  "Free Meal Count (K-12)": Count.' in text
  assert '  "user": Reserved word.' in text
  assert "  plain: Plain." in text
  assert 'JOIN "Free Meal Count (K-12)" -> "Account"."Id"' in text
