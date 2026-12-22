import json

import pytest
import yaml
from fastapi.testclient import TestClient

from analyst.review.audit import AuditLog
from analyst.review.service import Conflict, Invalid, NotFound, ReviewService
from analyst.semantic.draft import to_yaml
from analyst.semantic.model import Column, Metric, Table
from apps.api.main import create_app

REVIEWER = {"name": "Test Reviewer", "id": "t@example.com", "role": "steward"}


def _column(description, confidence="medium", values=None):
    return Column(description=description, confidence=confidence, values=values or {})


def _fixture_tables() -> list[Table]:
    """Self-contained drafts, so tests never depend on the state of the real review."""
    bond = Table(
        database="toxicology",
        table="bond",
        description="One row per chemical bond.",
        confidence="high",
        columns={
            "bond_id": _column("Bond identifier", "high"),
            "molecule_id": _column("Owning molecule", "high"),
            "bond_type": _column("Bond symbol", "medium", {"-": "single bond", "=": "double bond"}),
        },
        metrics=[
            Metric(
                name="bond_type_distribution",
                description="Bonds per type",
                sql="SELECT bond_type, count(*) FROM bond GROUP BY 1",
                confidence="medium",
            )
        ],
    )
    atom = Table(
        database="toxicology",
        table="atom",
        description="One row per atom.",
        confidence="medium",
        columns={"atom_id": _column("Atom identifier", "low")},
    )
    return [bond, atom]


BOND_PROFILE = [
    {
        "column": "bond_type",
        "type": "text",
        "row_count": 10,
        "distinct_count": 2,
        "null_rate": 0.0,
        "top_values": [["-", 8], ["=", 2]],
        "samples": ["=", "-"],
        "patterns": {},
        "flags": [],
    }
]


@pytest.fixture
def svc(tmp_path):
    layer = tmp_path / "layer" / "toxicology"
    layer.mkdir(parents=True)
    for table in _fixture_tables():
        (layer / f"{table.table}.yaml").write_text(to_yaml(table))
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    (profiles / "toxicology.json").write_text(
        json.dumps({"db_id": "toxicology", "tables": {"bond": BOND_PROFILE}})
    )
    return ReviewService(tmp_path / "layer", profiles, AuditLog(tmp_path / "audit.jsonl"))


def pick(svc, kind="column", name="bond_type", table="bond"):
    return svc.entry("toxicology", table, kind, name)


def test_lists_entries_lowest_confidence_first_and_filters(svc):
    rows = svc.entries("toxicology", status="unreviewed")
    order = ["low", "medium", "high"]
    assert [order.index(r["confidence"]) for r in rows] == sorted(
        order.index(r["confidence"]) for r in rows
    )
    assert {r["kind"] for r in rows} == {"table", "column", "metric"}
    assert all(r["table"] == "atom" for r in svc.entries("toxicology", table="atom"))


def test_entry_returns_draft_and_evidence(svc):
    detail = pick(svc)
    assert detail["draft"]["values"]["-"] == "single bond"
    assert detail["evidence"]["top_values"][0][0] == "-"


def test_accept_marks_approved_writes_yaml_and_audits(svc):
    entry = pick(svc)
    event = svc.decide(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="column",
        name="bond_type",
        action="accept",
        expected_version=entry["version"],
        note="checked in psql",
        client="test",
    )
    saved = yaml.safe_load((svc.layer_dir / "toxicology/bond.yaml").read_text())
    assert saved["columns"]["bond_type"]["source"] == "human_approved"
    assert event["reviewer"]["name"] == "Test Reviewer"
    assert event["before"]["source"] == "llm_draft" and event["after"]["source"] == "human_approved"
    assert event["timestamp"].endswith("+00:00") and event["note"] == "checked in psql"
    assert pick(svc)["status"] == "approved"
    assert svc.databases()[0]["approved"] == 1


def test_edit_changes_fields_and_reject_marks_rejected(svc):
    entry = pick(svc)
    svc.decide(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="column",
        name="bond_type",
        action="edit",
        expected_version=entry["version"],
        changes={"description": "Bond order symbol", "confidence": "medium"},
    )
    after = pick(svc)
    assert after["draft"]["description"] == "Bond order symbol" and after["confidence"] == "medium"
    svc.decide(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="metric",
        name="bond_type_distribution",
        action="reject",
        expected_version=svc.entry("toxicology", "bond", "metric", "bond_type_distribution")[
            "version"
        ],
    )
    assert (
        svc.entry("toxicology", "bond", "metric", "bond_type_distribution")["status"] == "rejected"
    )


def test_table_description_can_be_reviewed(svc):
    entry = pick(svc, "table", "bond")
    svc.decide(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="table",
        name="bond",
        action="accept",
        expected_version=entry["version"],
    )
    assert pick(svc, "table", "bond")["status"] == "approved"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"reviewer": {"name": " "}}, Invalid),
        ({"action": "edit"}, Invalid),  # edit without changes
        ({"action": "accept", "changes": {"notes": "x"}}, Invalid),
        ({"action": "edit", "changes": {"source": "llm_draft"}}, Invalid),  # not editable
        ({"action": "edit", "changes": {"confidence": "certain"}}, Invalid),
        ({"expected_version": "stale"}, Conflict),
        ({"name": "nope"}, NotFound),
        ({"db": "../etc"}, NotFound),
    ],
)
def test_bad_decisions_are_refused_and_change_nothing(svc, kwargs, error):
    base = dict(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="column",
        name="bond_type",
        action="accept",
        expected_version=pick(svc)["version"],
    )
    with pytest.raises(error):
        svc.decide(**{**base, **kwargs})
    assert svc.audit.read() == []
    assert pick(svc)["status"] == "unreviewed"


def test_audit_chain_detects_tampering_and_measures_review_time(svc):
    for name in ("bond_id", "molecule_id"):
        e = pick(svc, name=name)
        svc.decide(
            reviewer=REVIEWER,
            db="toxicology",
            table="bond",
            kind="column",
            name=name,
            action="accept",
            expected_version=e["version"],
        )
    assert svc.audit.verify() == {"ok": True, "events": 2, "first_broken_index": None}
    stats = svc.audit.review_time("toxicology")
    assert stats["decisions"] == 2 and stats["reviewers"] == ["Test Reviewer"]
    lines = svc.audit.path.read_text().splitlines()
    first = json.loads(lines[0])
    first["note"] = "edited later"
    svc.audit.path.write_text("\n".join([json.dumps(first), *lines[1:]]) + "\n")
    assert svc.audit.verify()["ok"] is False


def test_api_round_trip_and_api_key(svc, monkeypatch):
    client = TestClient(create_app(svc))
    assert client.get("/v1/health").json() == {"ok": True}
    assert client.get("/v1/databases").json()[0]["db"] == "toxicology"
    entry = client.get("/v1/databases/toxicology/tables/bond/entries/column/bond_type").json()
    body = {
        "reviewer": REVIEWER,
        "db": "toxicology",
        "table": "bond",
        "kind": "column",
        "name": "bond_type",
        "action": "accept",
        "expected_version": entry["version"],
        "client": "pytest",
    }
    assert client.post("/v1/decisions", json=body).status_code == 201
    assert client.post("/v1/decisions", json=body).status_code == 409  # stale version
    assert client.get("/v1/audit?db=toxicology").json()[0]["client"] == "pytest"
    assert client.get("/v1/audit/verify").json()["ok"] is True
    assert client.get("/v1/databases/nope/entries").status_code == 404
    assert client.post("/v1/decisions", json={**body, "action": "edit"}).status_code in (409, 422)

    monkeypatch.setenv("REVIEW_API_KEY", "secret")
    assert client.get("/v1/databases").status_code == 401
    assert client.get("/v1/databases", headers={"X-API-Key": "secret"}).status_code == 200


def bulk_items(svc, names, table="bond"):
    return [
        {
            "db": "toxicology",
            "table": table,
            "kind": "column",
            "name": n,
            "expected_version": pick(svc, name=n, table=table)["version"],
        }
        for n in names
    ]


def test_bulk_accept_audits_each_entry_and_skips_stale_ones(svc):
    items = bulk_items(svc, ["bond_id", "molecule_id", "bond_type"])
    items[1]["expected_version"] = "stale"
    out = svc.decide_many(reviewer=REVIEWER, items=items, action="accept", note="batch check")
    assert (out["total"], out["succeeded"], out["failed"]) == (3, 2, 1)
    assert [r["ok"] for r in out["results"]] == [True, False, True]
    assert "Conflict" in out["results"][1]["error"]
    events = svc.audit.read()
    assert len(events) == 2 and {e["bulk_id"] for e in events} == {out["bulk_id"]}
    assert {e["note"] for e in events} == {"batch check"}
    assert pick(svc, name="molecule_id")["status"] == "unreviewed"
    assert svc.audit.verify()["ok"] is True


def test_bulk_rejects_edit_empty_and_anonymous_requests(svc):
    items = bulk_items(svc, ["bond_id"])
    for kwargs in (
        {"action": "edit"},
        {"items": []},
        {"items": items * 501},
        {"reviewer": {"name": ""}},
    ):
        with pytest.raises(Invalid):
            svc.decide_many(**{"reviewer": REVIEWER, "items": items, "action": "accept", **kwargs})
    assert svc.audit.read() == []


def test_bulk_api(svc):
    client = TestClient(create_app(svc))
    body = {
        "reviewer": REVIEWER,
        "action": "reject",
        "items": bulk_items(svc, ["bond_id", "bond_type"]),
        "client": "pytest",
    }
    out = client.post("/v1/decisions/bulk", json=body).json()
    assert out["succeeded"] == 2 and pick(svc, name="bond_id")["status"] == "rejected"
    assert client.post("/v1/decisions/bulk", json={**body, "action": "edit"}).status_code == 422
    assert client.post("/v1/decisions/bulk", json={**body, "items": []}).status_code == 422


def test_table_entry_stays_valid_when_its_columns_are_decided(svc):
    table_entry = pick(svc, "table", "bond")
    svc.decide(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="column",
        name="bond_id",
        action="accept",
        expected_version=pick(svc, name="bond_id")["version"],
    )
    assert pick(svc, "table", "bond")["version"] == table_entry["version"]
    event = svc.decide(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="table",
        name="bond",
        action="accept",
        expected_version=table_entry["version"],
    )
    assert set(event["after"]) == {"table", "description", "confidence", "source"}
    saved = yaml.safe_load((svc.layer_dir / "toxicology/bond.yaml").read_text())
    assert saved["columns"]["bond_id"]["source"] == "human_approved"  # column decision kept


AI = {"name": "Claude (AI assistant)", "id": "claude-code", "role": "ai_assistant"}


def test_ai_edit_is_audited_under_its_own_name_and_stays_unreviewed(svc):
    entry = pick(svc)
    svc.decide(
        reviewer=REVIEWER,
        db="toxicology",
        table="bond",
        kind="column",
        name="bond_type",
        action="accept",
        expected_version=entry["version"],
    )
    approved = pick(svc)
    assert approved["status"] == "approved"

    event = svc.decide(
        reviewer=AI,
        db="toxicology",
        table="bond",
        kind="column",
        name="bond_type",
        action="edit",
        expected_version=approved["version"],
        changes={"notes": "Fixed from data."},
        note="validator finding 7",
    )

    after = pick(svc)
    assert event["reviewer"]["role"] == "ai_assistant"
    assert after["status"] == "unreviewed" and after["source"] == "llm_draft"
    assert after["draft"]["notes"] == "Fixed from data."
    assert svc.audit.verify()["ok"]  # the chain is still intact


@pytest.mark.parametrize("action", ["accept", "reject"])
def test_ai_assistant_cannot_accept_or_reject(svc, action):
    entry = pick(svc)
    with pytest.raises(Invalid):
        svc.decide(
            reviewer=AI,
            db="toxicology",
            table="bond",
            kind="column",
            name="bond_type",
            action=action,
            expected_version=entry["version"],
        )
    assert pick(svc)["status"] == "unreviewed"
