import pytest

from evals.runners.loader import DEFAULT_PATH, load_questions
from evals.runners.split import Split, load_split, make_split, save_split

DBS = [f"db{i}" for i in range(11)]


def test_sizes_and_no_overlap():
    s = make_split(DBS, seed=1)
    assert len(s.held_out) == 3
    assert len(s.tuning) == 8
    assert set(s.tuning).isdisjoint(s.held_out)
    assert set(s.tuning) | set(s.held_out) == set(DBS)


def test_same_seed_gives_same_split_regardless_of_input_order():
    assert make_split(DBS, seed=7) == make_split(list(reversed(DBS)), seed=7)


def test_different_seed_can_give_different_split():
    held = {make_split(DBS, seed=s).held_out for s in range(20)}
    assert len(held) > 1


def test_duplicates_in_input_are_ignored():
    assert make_split(DBS + DBS, seed=3) == make_split(DBS, seed=3)


def test_save_and_load_roundtrip(tmp_path):
    s = make_split(DBS, seed=5)
    path = tmp_path / "cfg" / "split.json"  # parent folder does not exist yet
    save_split(s, path)
    assert load_split(path) == s


def test_role_lookup():
    s = Split(seed=0, tuning=("a",), held_out=("b",))
    assert s.role("a") == "tuning"
    assert s.role("b") == "held_out"
    with pytest.raises(KeyError):
        s.role("c")


def test_overlap_is_rejected():
    with pytest.raises(ValueError):
        Split(seed=0, tuning=("a", "b"), held_out=("b",))


@pytest.mark.skipif(not DEFAULT_PATH.exists(), reason="BIRD data not downloaded")
def test_saved_split_covers_every_database_in_the_dataset():
    split = load_split()
    in_data = {q.db_id for q in load_questions()}
    assert set(split.tuning) | set(split.held_out) == in_data
    assert len(split.held_out) == 3
