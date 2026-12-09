"""Draw the tuning / held-out split once and save it to evals/config/split.json.

Usage:
    uv run python -m scripts.make_split

Refuses to run if the split file already exists. Redrawing after you have seen results
would break the holdout, so there is deliberately no --force flag. To redraw, delete the
file yourself and accept that earlier results no longer share the same held-out set.
"""

from __future__ import annotations

from evals.runners.loader import load_questions
from evals.runners.split import DEFAULT_SEED, SPLIT_PATH, make_split, save_split


def main() -> None:
    if SPLIT_PATH.exists():
        raise SystemExit(f"{SPLIT_PATH} already exists; not redrawing the split.")

    questions = load_questions()
    split = make_split([q.db_id for q in questions], seed=DEFAULT_SEED)
    save_split(split)

    counts = {}
    for q in questions:
        counts[q.db_id] = counts.get(q.db_id, 0) + 1
    print(f"seed {split.seed}, saved to {SPLIT_PATH}")
    for name, dbs in (("tuning", split.tuning), ("held_out", split.held_out)):
        total = sum(counts[d] for d in dbs)
        print(f"{name}: {len(dbs)} databases, {total} questions")
        for d in dbs:
            print(f"  {d} ({counts[d]})")


if __name__ == "__main__":
    main()
