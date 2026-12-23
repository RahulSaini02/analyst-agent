"""Send real app traces to Langfuse without calling the model (T16.4 smoke test).

Usage: uv run python -m scripts.trace_smoke      (needs make up, make langfuse-up, keys in .env)

Runs three turns of one chat session through the real service, graph and database (financial):
two questions and one refused request, then records thumbs-up feedback on the first. The model is
a scripted stand-in named "scripted-fake" (so Langfuse prices nothing), and every trace is tagged
smoke-test and fake-model so it is easy to filter out. The usage log goes to a temporary folder,
not the app's dashboard. Prints the trace links and the observation tree of the first trace,
fetched back from the Langfuse API. Keys are never printed.
"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from langfuse import propagate_attributes

from analyst.agents.factory import AGENT_CONFIGS, ThreadRunner, build_agent_apps
from analyst.agents.narrator import make_narrator
from analyst.llm.client import Completion
from analyst.observability import tracing
from analyst.observability.usage import UsageStore
from analyst.service.analyst import AGENT_MAX_ROWS, AnalystService

DB_ID = "financial"
QUESTIONS = {  # question -> the SQL the stand-in writes for it
  "How many accounts are there?": "SELECT COUNT(*) FROM account;",
  "How many clients are women?": "SELECT COUNT(*) FROM client WHERE gender = 'F';",
}
REFUSED = "Delete every account opened before 1995."


class ScriptedModel:
  """Stands in for Claude: writes the scripted SQL for the question found in the prompt."""

  model, max_tokens, thinking, effort = "scripted-fake", 8000, {"type": "adaptive"}, "low"

  def complete(self, system, user, prefix=""):
    sql = next((s for q, s in QUESTIONS.items() if q in user), "SELECT 1;")
    return Completion(
      text=f"```sql\n{sql}\n```",
      input_tokens=1200,
      output_tokens=40,
      latency_s=0.0,
      model=self.model,
      stop_reason="end_turn",
      cache_read_tokens=1000,
      thinking="(scripted stand-in: no real thinking)",
    )


class ScriptedNarrator(ScriptedModel):
  def complete(self, system, user, prefix=""):
    reply = super().complete(system, user, prefix)
    reply.text = "The table above answers the question."
    return reply


def langfuse_get(host: str, auth: str, path: str) -> dict | None:
  request = urllib.request.Request(host + path, headers={"Authorization": f"Basic {auth}"})
  try:
    with urllib.request.urlopen(request, timeout=10) as response:
      return json.load(response)
  except urllib.error.HTTPError as exc:
    if exc.code == 404:
      return None
    raise


def print_tree(observations: list[dict]) -> None:
  children: dict[str | None, list[dict]] = {}
  for obs in observations:
    children.setdefault(obs.get("parentObservationId"), []).append(obs)
  ids = {o["id"] for o in observations}

  def show(obs: dict, depth: int) -> None:
    usage = obs.get("usageDetails") or {}
    extra = f" model={obs.get('model')}" if obs.get("type") == "GENERATION" else ""
    tokens = f" tokens={usage.get('total', sum(usage.values()))}" if usage else ""
    level = f" [{obs.get('level')}]" if obs.get("level") not in (None, "DEFAULT") else ""
    print(f"  {'  ' * depth}{obs['name']} ({obs.get('type', '').lower()}){extra}{tokens}{level}")
    for child in sorted(children.get(obs["id"], []), key=lambda o: o.get("startTime") or ""):
      show(child, depth + 1)

  roots = [o for o in observations if o.get("parentObservationId") not in ids]
  for root in sorted(roots, key=lambda o: o.get("startTime") or ""):
    show(root, 0)


def main() -> None:
  if not tracing.init_tracing(environment="development"):
    sys.exit("Langfuse keys not found in .env or the environment; see README, Tracing.")
  host, public, secret = tracing.langfuse_settings()
  auth = base64.b64encode(f"{public}:{secret}".encode()).decode()

  folder = Path(tempfile.mkdtemp(prefix="trace_smoke_"))
  apps = build_agent_apps(
    AGENT_CONFIGS["agent_vu"],
    model=ScriptedModel.model,
    db_ids=[DB_ID],
    trace_dir=folder / "traces",
    client_factory=lambda effort: ScriptedModel(),
    runner=ThreadRunner(max_rows=AGENT_MAX_ROWS),
  )
  narrator = make_narrator(tracing.TracedClient(ScriptedNarrator(), "narrate-answer"))
  service = AnalystService(apps, narrator, UsageStore(folder / "usage.sqlite"), None)

  session = f"smoke-{uuid.uuid4().hex[:8]}"
  answers = []
  with propagate_attributes(tags=["smoke-test", "fake-model"]):
    for question in [*QUESTIONS, REFUSED]:
      answer = service.ask(DB_ID, question, session_id=session, user_name="smoke-tester")
      answers.append(answer)
      print(f"{answer.status:>10}  {question}")
  service.feedback(answers[0].query_id, 1, "smoke test: correct count")
  tracing.flush()

  projects = langfuse_get(host, auth, "/api/public/projects") or {}
  project_id = (projects.get("data") or [{}])[0].get("id", "")
  print(f"\nsession {session}: {host}/project/{project_id}/sessions/{session}")
  for answer in answers:
    print(f"trace: {host}/project/{project_id}/traces/{tracing.trace_id_for(answer.query_id)}")

  # Langfuse v4 reads: observations (v2) and scores (v3); GET /api/public/traces is gone.
  first = tracing.trace_id_for(answers[0].query_id)
  fields = "core,basic,time,io,metadata,model,usage,trace_context"
  for _ in range(45):  # ingestion is asynchronous: wait for the worker to store the trace
    found = langfuse_get(
      host, auth, f"/api/public/v2/observations?traceId={first}&limit=100&fields={fields}"
    )
    observations = (found or {}).get("data") or []
    scores = (langfuse_get(host, auth, f"/api/public/v3/scores?traceId={first}") or {}).get("data")
    if len(observations) >= 8 and scores:
      break
    time.sleep(2)
  else:
    sys.exit("the first trace did not arrive complete within 90 seconds")
  root = next(o for o in observations if o["name"] == "answer-question")
  print(
    f"\nfirst trace: name={root.get('traceName')} session={root.get('sessionId')} "
    f"user={root.get('userId')} env={root.get('environment')} tags={root.get('tags')} "
    f"release={root.get('release')} scores={[(x['name'], x['value']) for x in scores]}"
  )
  print_tree(observations)


if __name__ == "__main__":
  main()
