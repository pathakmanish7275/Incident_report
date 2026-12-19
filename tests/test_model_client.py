from app.model import replay_key, strip_reasoning


def test_reasoning_blocks_stripped():
    assert strip_reasoning("<think>secret</think>\n{\"a\": 1}") == '{"a": 1}'


def test_replay_key_changes_with_any_input():
    base = replay_key("r", "fp", "m")
    assert base != replay_key("r2", "fp", "m") != replay_key("r", "fp2", "m") != replay_key("r", "fp", "m2")
