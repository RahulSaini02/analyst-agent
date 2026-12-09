from evals.runners.loader import load_unstable_ids


def test_load_unstable_ids(tmp_path):
    f = tmp_path / "unstable.json"
    f.write_text('{"unstable": [{"question_id": 7}, {"question_id": 9}]}', encoding="utf-8")
    assert load_unstable_ids(f) == {7, 9}
