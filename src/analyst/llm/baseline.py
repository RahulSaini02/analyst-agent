"""Single-call baselines (conditions A, B and C): schema in, one SQL query out."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from analyst.catalog.schema_text import schema_text
from analyst.llm.types import Prediction
from analyst.semantic.render import render_layer

PROMPT_DIR = Path(__file__).parent.parent / "prompts"


@dataclass(frozen=True)
class Condition:
  """One eval condition is data: which prompt file, and whether the hint and layer are sent."""

  name: str
  prompt_version: str
  use_evidence: bool
  use_layer: bool = False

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


# Optional language tag after the opening fence, for example ```sql or ```postgresql.
_FENCE = re.compile(
  r"```(?:sql|postgresql|postgres|pgsql)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE
)


def extract_sql(text: str) -> str:
  """Return the SQL inside the first code fence, or the stripped text if there is none."""
  text = text.strip()
  match = _FENCE.search(text)
  return match.group(1).strip() if match else text


def make_single_call_predictor(client, conn, condition: Condition):
  """Build a predictor: Question -> Prediction, one model call per question."""
  system = load_system_prompt(condition.prompt_version)
  schemas: dict[str, str] = {}  # one schema string per db_id
  layers: dict[str, str] = {}  # one layer string per db_id

  def predict(q) -> Prediction:
    if q.db_id not in schemas:
      schemas[q.db_id] = schema_text(q.db_id, conn)
    if condition.use_layer and q.db_id not in layers:
      layers[q.db_id] = render_layer(q.db_id)

    evidence = q.evidence if condition.use_evidence else ""
    layer = layers[q.db_id] if condition.use_layer else ""
    user = build_user_message(q.question, schemas[q.db_id], evidence, layer)
    c = client.complete(system, user)

    return Prediction(
      sql=extract_sql(c.text),
      model_latency_s=c.latency_s,
      input_tokens=c.input_tokens,
      output_tokens=c.output_tokens,
      prompt_version=condition.prompt_version,
      model=c.model,
    )

  return predict
