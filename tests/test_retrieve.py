"""Tests for table retrieval (T10 follow-up). Synthetic tables only."""

from analyst.semantic.model import Table
from analyst.semantic.render import render_for_question, render_table
from analyst.semantic.retrieve import select_tables, words


def col(description: str, **kw) -> dict:
  return {"description": description, "confidence": "high", "source": "human_approved", **kw}


def make(name: str, description: str, columns: dict, joins=(), **kw) -> Table:
  return Table.model_validate(
    {
      "database": "shop",
      "table": name,
      "description": description,
      "confidence": "high",
      "source": "human_approved",
      "columns": columns,
      "joins": [
        {"column": c, "references": r, "confidence": "high", "source": "schema"} for c, r in joins
      ],
      **kw,
    }
  )


def shop() -> list[Table]:
  return [
    make(
      "customer",
      "One row per customer.",
      {"customer_id": col("Customer key."), "city": col("City the customer lives in.")},
    ),
    make(
      "invoice",
      "One row per invoice issued to a customer.",
      {
        "invoice_id": col("Invoice key."),
        "customer_id": col("Customer billed."),
        "total": col("Invoice amount."),
      },
      joins=[("customer_id", "customer.customer_id")],
    ),
    make(
      "warehouse",
      "Storage sites.",
      {"site_id": col("Site key."), "capacity": col("Pallet capacity of the site.")},
    ),
    make(
      "shipment",
      "Goods leaving a warehouse.",
      {"shipment_id": col("Key."), "site_id": col("Origin warehouse site.")},
      joins=[("site_id", "warehouse.site_id")],
    ),
  ]


def test_words_drops_stopwords_and_stems_plurals():
  assert words("How many Invoices are there for customers?") == {"invoice", "customer"}


def test_table_named_in_the_question_ranks_first():
  assert select_tables("What is the total of each invoice?", shop(), expand=0)[0] == "invoice"


def test_column_words_count_too():
  assert select_tables("Which sites have the most pallet capacity?", shop(), expand=0)[0] == (
    "warehouse"
  )


def test_foreign_key_neighbours_of_the_best_table_are_added():
  names = select_tables("What is the total of each invoice?", shop(), k=1, expand=1)
  assert names == ["invoice", "customer"]  # the customer table is joined to invoice


def test_expand_zero_adds_no_neighbours():
  assert select_tables("What is the total of each invoice?", shop(), k=1, expand=0) == ["invoice"]


def test_no_overlap_returns_nothing():
  assert select_tables("Zebra quantum xylophone?", shop()) == []


def test_selection_is_deterministic():
  q = "invoice customer city total"
  assert select_tables(q, shop()) == select_tables(q, shop())


def test_rejected_columns_do_not_attract_questions():
  tables = shop()
  tables[0] = make(
    "customer",
    "One row per customer.",
    {"customer_id": col("Key."), "zebra": col("Zebra.", source="human_rejected")},
  )
  assert "customer" not in select_tables("zebra", tables, expand=0)


def test_render_for_question_renders_lean_blocks_only_for_selected_tables():
  text = render_for_question(shop(), "What is the total of each invoice?", k=1)
  assert text.startswith("TABLE invoice:")
  assert "TABLE customer:" in text  # the neighbour
  assert "warehouse" not in text and "JOIN" not in text


def test_render_for_question_is_empty_when_nothing_matches():
  assert render_for_question(shop(), "Zebra quantum?") == ""


def test_lean_drops_joins_key_only_columns_filler_notes_and_extra_sentences():
  table = make(
    "loan",
    "One row per loan. 682 loans in total. Granted by the bank.",
    {
      "loan_id": col("Unique identifier of the loan (primary key)."),
      "account_id": col("Account the loan belongs to; joins to account.account_id."),
      "date": col("Date granted.", notes="Stored as a proper date type."),
      "status": col("Repayment status.", values={"A": "fine"}, notes="A is good."),
    },
    joins=[("account_id", "account.account_id")],
  )
  lean = render_table(table, lean=True)
  assert lean == (
    "TABLE loan: One row per loan.\n"
    "  date: Date granted.\n"
    "  status: Repayment status. Note: A is good.\n"
    "    values: 'A' = fine"
  )
  full = render_table(table)
  assert "JOIN account_id -> account.account_id" in full
  assert "loan_id: Unique identifier" in full and "Stored as a proper date type." in full


def test_lean_skips_identity_and_yes_no_value_maps_but_keeps_real_ones():
  table = make(
    "card",
    "Cards.",
    {
      "language": col("Language.", values={"French": "french", "German": "German"}),
      "hasfoil": col("Printed in foil.", values={"0": "no", "1": "yes"}),
      "status": col("Status.", values={"A": "fine"}),
    },
  )
  lean = render_table(table, lean=True)
  assert "language: Language." in lean and "values: 'French'" not in lean
  assert "hasfoil: Printed in foil." in lean and "'0' = no" not in lean
  assert "values: 'A' = fine" in lean
  full = render_table(table)
  assert "'0' = no; '1' = yes" in full  # the full layer is unchanged
