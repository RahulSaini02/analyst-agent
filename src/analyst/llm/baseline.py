"""Single-call baselines (conditions A and B): schema in, one SQL query out."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from analyst.catalog.schema_text import schema_text
from analyst.llm.types import Prediction

PROMPT_DIR = Path(__file__).parent.parent / "prompts"


@dataclass(frozen=True)
class Condition:
    """One eval condition is data: which prompt file, and whether the hint is sent."""

    name: str
    prompt_version: str
    use_evidence: bool

    @property
    def run_name(self) -> str:
        """Default records file stem: condition plus prompt number, e.g. baseline_b_v2."""
        return f"{self.name}_{self.prompt_version.rsplit('_', 1)[-1]}"


# A and B share one system prompt on purpose: the only difference is the evidence block,
# so the A to B gap measures the hint and nothing else.
CONDITIONS: dict[str, Condition] = {
    "baseline_a": Condition("baseline_a", "baseline_a_v2", use_evidence=False),
    "baseline_b": Condition("baseline_b", "baseline_a_v2", use_evidence=True),
}


def load_system_prompt(version: str) -> str:
    prompt_path = PROMPT_DIR / f"{version}.md"
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt file {prompt_path} does not exist.")
    return prompt_path.read_text().rstrip()


def build_user_message(question: str, schema: str, evidence: str = "") -> str:
    """Question, schema, then the evidence block only when there is evidence."""
    message = f"<question>{question}</question>\n\n<schema>{schema}</schema>"
    if evidence.strip():
        message += f"\n\n<evidence>{evidence.strip()}</evidence>"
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

    def predict(q) -> Prediction:
        if q.db_id not in schemas:
            schemas[q.db_id] = schema_text(q.db_id, conn)
        evidence = q.evidence if condition.use_evidence else ""
        user = build_user_message(q.question, schemas[q.db_id], evidence)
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
