import re
from dataclasses import dataclass
from pathlib import Path

from analyst.catalog.schema_text import schema_text

BASELINE_PROMPT_DIR = Path(__file__).parent.parent / "prompts"
PROMPT_VERSION = "baseline_a_v2"


@dataclass(frozen=True)
class Prediction:
    sql: str
    model_latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    prompt_version: str = ""  # "" when no prompt was used (gold-as-prediction)
    model: str = ""  # model id the API reported, "" when no model was called


def load_system_prompt(version: str = PROMPT_VERSION) -> str:
    prompt_path = BASELINE_PROMPT_DIR / f"{version}.md"
    if not prompt_path.exists():
        raise FileNotFoundError(f"Prompt file {prompt_path} does not exist.")
    return prompt_path.read_text().rstrip()


def build_user_message(question: str, schema: str) -> str:
    return f"""<question>{question}</question>\n\n<schema>{schema}</schema>"""


def extract_sql(text: str) -> str:
    # Strip leading/trailing whitespace
    text = text.strip()

    # Regex to match fenced code blocks with optional "sql" language specifier
    fence_pattern = r"```(?:sql)?\s*(.*?)\s*```"
    match = re.search(fence_pattern, text, re.DOTALL)

    if match:
        # If a fenced block is found, return the content inside the fence
        return match.group(1).strip()
    else:
        # If no fenced block is found, return the original text stripped
        return text


def make_baseline_a_predictor(client, conn):
    system = load_system_prompt()
    schemas = {}  # cache: one schema string per db_id

    def predict(q) -> Prediction:
        if q.db_id not in schemas:
            schemas[q.db_id] = schema_text(q.db_id, conn)
        user = build_user_message(q.question, schemas[q.db_id])
        c = client.complete(system, user)
        return Prediction(
            sql=extract_sql(c.text),
            model_latency_s=c.latency_s,
            input_tokens=c.input_tokens,
            output_tokens=c.output_tokens,
            prompt_version=PROMPT_VERSION,
            model=c.model,
        )

    return predict


if __name__ == "__main__":
    import random
    import sys

    # evals/ lives at the repo root and is not an installed package, so make the root
    # importable when this file is run directly (e.g. the IDE run button).
    ROOT = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(ROOT))

    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")  # real environment variables still win

    from analyst.connectors.sql_runner import connect_readonly
    from analyst.llm.client import AnthropicClient
    from evals.runners.loader import load_questions
    from evals.runners.split import load_split

    N_QUESTIONS = 20
    SEED = 0  # fixed so every run draws the same 20 questions

    conn = connect_readonly()
    client = AnthropicClient(model="claude-sonnet-5-5", max_tokens=2000)
    predictor = make_baseline_a_predictor(client, conn)

    # Tuning databases only: held-out questions must not be looked at before the final run.
    tuning = set(load_split().tuning)
    pool = [q for q in load_questions() if q.db_id in tuning]
    sample = random.Random(SEED).sample(pool, N_QUESTIONS)

    for q in sample:
        pred = predictor(q)
        print(f"[{q.question_id}] {q.db_id}: {q.question}")
        print(pred.sql)
        print()
