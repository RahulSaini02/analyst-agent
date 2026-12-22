"""Single-call baselines (conditions A, B and C): schema in, one SQL query out."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from analyst.catalog.schema_text import schema_text
from analyst.llm.types import Prediction
from analyst.semantic.render import load_tables, render_for_question, render_layer

PROMPT_DIR = Path(__file__).parent.parent / "prompts"


@dataclass(frozen=True)
class Condition:
  """One eval condition is data: which prompt file, and whether the hint and layer are sent."""

  name: str
  prompt_version: str
  use_evidence: bool
  use_layer: bool = False
  # "full": the whole layer for the database. "retrieved": only the tables the question needs,
  # trimmed (lean) form. Ignored when use_layer is False.
  layer_mode: str = "full"

  @property
  def run_name(self) -> str:
    """Default records file stem: condition plus prompt number, e.g. baseline_b_v2."""
    return f"{self.name}_{self.prompt_version.rsplit('_', 1)[-1]}"


# A and B share one system prompt on purpose: the only difference is the evidence block,
# so the A to B gap measures the hint and nothing else.
CONDITIONS: dict[str, Condition] = {
  "baseline_a": Condition("baseline_a", "baseline_a_v2", use_evidence=False),
  "baseline_b": Condition("baseline_b", "baseline_a_v2", use_evidence=True),
  "baseline_c": Condition("baseline_c", "baseline_c_v1", use_evidence=False, use_layer=True),
  # C2 is the layer ablation: C plus the evidence hint, same prompt as C. C2 vs C isolates
  # the hint; C2 vs B shows whether the layer adds anything once the hint is given.
  "baseline_c2": Condition("baseline_c2", "baseline_c_v1", use_evidence=True, use_layer=True),
  # C3 is C with the layer cut down: only the tables the question needs, in lean form.
  # Same prompt as C, so C3 vs C measures retrieval and trimming and nothing else.
  "baseline_c3": Condition(
    "baseline_c3", "baseline_c_v1", use_evidence=False, use_layer=True, layer_mode="retrieved"
  ),
  # C4 is C3 plus the evidence hint (an ablation like C2, not a deployable condition).
  "baseline_c4": Condition(
    "baseline_c4", "baseline_c_v1", use_evidence=True, use_layer=True, layer_mode="retrieved"
  ),
}


def load_system_prompt(version: str) -> str:
  prompt_path = PROMPT_DIR / f"{version}.md"
  if not prompt_path.exists():
    raise FileNotFoundError(f"Prompt file {prompt_path} does not exist.")
  return prompt_path.read_text().rstrip()


def build_user_message(
  question: str, schema: str, evidence: str = "", semantic_layer: str = ""
) -> str:
  """Question, schema, then the evidence and semantic layer blocks only when non-blank."""
  message = f"<question>{question}</question>\n\n<schema>{schema}</schema>"

  if evidence.strip():
    message += f"\n\n<evidence>{evidence.strip()}</evidence>"

  if semantic_layer.strip():
    message += f"\n\n<semantic_layer>{semantic_layer.strip()}</semantic_layer>"

  return message


def build_cached_parts(
  question: str, schema: str, evidence: str = "", layer: str = "", layer_in_prefix: bool = False
) -> tuple[str, str]:
  """Split the user message into (prefix, tail) for prompt caching.

  The prefix is what repeats across questions of one database: the schema, and the full layer
  when it is the same for every question. The tail is what changes: a per-question layer, the
  evidence and the question last. Same content as build_user_message, in a different order.
  """
  layer = layer.strip()
  prefix = f"<schema>{schema}</schema>"
  tail = []
  if layer and layer_in_prefix:
    prefix += f"\n\n<semantic_layer>{layer}</semantic_layer>"
  elif layer:
    tail.append(f"<semantic_layer>{layer}</semantic_layer>")
  if evidence.strip():
    tail.append(f"<evidence>{evidence.strip()}</evidence>")
  tail.append(f"<question>{question}</question>")
  return prefix, "\n\n".join(tail)


# Optional language tag after the opening fence, for example ```sql or ```postgresql.
_FENCE = re.compile(
  r"```(?:sql|postgresql|postgres|pgsql)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE
)


def extract_sql(text: str) -> str:
  """Return the SQL inside the first code fence, or the stripped text if there is none."""
  text = text.strip()
  match = _FENCE.search(text)
  return match.group(1).strip() if match else text


def make_single_call_predictor(client, conn, condition: Condition, cached: bool = False):
  """Build a predictor: Question -> Prediction, one model call per question.

  cached=True sends the schema (and the full layer) as a cacheable prefix and puts the question
  last. That is a different prompt order, so its prompt_version carries a "+cache" suffix and
  runs made with it are not directly comparable with runs made without it.
  """
  system = load_system_prompt(condition.prompt_version)
  prompt_version = condition.prompt_version + ("+cache" if cached else "")
  schemas: dict[str, str] = {}  # one schema string per db_id
  layers: dict[str, str] = {}  # one full layer string per db_id (layer_mode "full")
  tables: dict[str, list] = {}  # parsed layer tables per db_id (layer_mode "retrieved")

  def predict(q) -> Prediction:
    if q.db_id not in schemas:
      schemas[q.db_id] = schema_text(q.db_id, conn)
    evidence = q.evidence if condition.use_evidence else ""
    layer = ""
    if condition.use_layer and condition.layer_mode == "retrieved":
      if q.db_id not in tables:
        tables[q.db_id] = load_tables(q.db_id)
      # The retriever sees only what the model sees: the question, plus the hint if it is sent.
      layer = render_for_question(tables[q.db_id], f"{q.question} {evidence}".strip())
    elif condition.use_layer:
      if q.db_id not in layers:
        layers[q.db_id] = render_layer(q.db_id)
      layer = layers[q.db_id]
    if cached:
      full_layer = condition.use_layer and condition.layer_mode == "full"
      prefix, tail = build_cached_parts(q.question, schemas[q.db_id], evidence, layer, full_layer)
      c = client.complete(system, tail, prefix=prefix)
    else:
      user = build_user_message(q.question, schemas[q.db_id], evidence, layer)
      c = client.complete(system, user)

    return Prediction(
      sql=extract_sql(c.text),
      model_latency_s=c.latency_s,
      input_tokens=c.input_tokens,
      output_tokens=c.output_tokens,
      prompt_version=prompt_version,
      model=c.model,
      cache_read_tokens=getattr(c, "cache_read_tokens", 0),
      cache_write_tokens=getattr(c, "cache_write_tokens", 0),
    )

  return predict
