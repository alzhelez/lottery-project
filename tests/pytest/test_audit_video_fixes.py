from datetime import datetime
import json
import zipfile

import pytest

from lottery import backup, change_points, numeric_meta as meta
from lottery.clock import moscow


def test_directory_change(tmp_path, monkeypatch):
    first = tmp_path / "first"
    monkeypatch.setenv("LOTTERY_DATA_DIR", str(first))
    change_points.set_reset("4x20", "2026-01-01")
    original = change_points.resets_path().read_bytes()
    monkeypatch.setenv("LOTTERY_DATA_DIR", str(tmp_path / "second"))
    assert not change_points.get_reset("4x20")
    change_points.set_reset("4x20", "2026-02-01")
    assert (first / "game_resets.json").read_bytes() == original


def test_moscow_wall_time():
    assert moscow(0) == datetime(1970, 1, 1, 3)


def test_failed_backup_is_not_published(data_dir):
    target = data_dir / "backup.zip"
    with pytest.raises(OSError):
        backup._write_zip(target, [(data_dir / "missing.json", "game_resets.json")])
    assert not target.exists()


def test_daily_repairs_and_checks_chunks(data_dir):
    folder = data_dir / "results" / "4x20"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "numeric_meta.json").write_text("{}")
    day = datetime(2026, 1, 1)
    first = backup.daily(day)
    with zipfile.ZipFile(first["path"], "w"):
        pass
    assert backup.daily(day)
    name = "numeric_meta_replay_checkpoint"
    chunk = "chunk-00000001-201.json"
    (folder / (name + ".json")).write_text(json.dumps({"chunks": [chunk]}))
    with pytest.raises(ValueError):
        backup.daily(day)
    chunks = folder / (name + "_chunks")
    chunks.mkdir()
    (chunks / chunk).write_text("[]")
    assert backup.daily(day)
    assert backup.daily(day) is None


def test_no_balancing_on_uniform_input():
    pytest.importorskip("sklearn")
    rows = [{"features": [0] * 8, "label": int(i < 200)} for i in range(1000)]
    model = meta._fit(rows)
    assert meta._probability([0] * 8, model) == pytest.approx(0.2, abs=0.001)


def test_features_match_direct_counts():
    draws = []
    for i in range(210):
        actual = [[1, 2, 3, 4 + i % 3], [3, 4, 5, 6 + i % 3]]
        draws.append(
            dict(
                draw_no=i,
                installation=str(i % 2),
                actual=actual,
                predictions=dict.fromkeys(meta.HYPOTHESES, actual),
                domain=[range(1, 9)] * 2,
            )
        )
    examples = meta.make_examples(draws)
    for install, blocks in examples.items():
        for b, candidates in blocks.items():
            for row in candidates:
                i = row["draw_no"]
                prior = [
                    d["actual"][int(b)]
                    for d in draws[:i]
                    if d["installation"] == install
                ]
                for group, value in zip([prior[-100:], prior], row["features"][-2:]):
                    assert value == sum(row["number"] in r for r in group) / max(
                        1, len(group)
                    )


def test_wrong_overlay():
    pytest.importorskip("cv2")
    import numpy as np
    from lottery.studio import is_game

    assert not is_game(np.zeros((360, 640, 3), dtype=np.uint8))


def test_mechanical_filter_per_target(monkeypatch):
    from types import SimpleNamespace
    import lp
    from lottery import journal

    data = SimpleNamespace(game=SimpleNamespace(slug="4x20"), draws=[1])
    written = []
    monkeypatch.setattr(lp, "game_activity", lambda d: {"active": True})
    monkeypatch.setattr(
        lp,
        "forecast_targets",
        lambda *args: [{"no": 2, "mechanism": "L"}, {"no": 3, "mechanism": "R"}],
    )
    monkeypatch.setattr(lp, "record_final", lambda *args: None)
    monkeypatch.setattr(
        journal, "record_many", lambda d, s, items, *args, **kw: written.extend(items)
    )
    lp.journal_record(data, "least_v2", [[1, 2, 3, 4]] * 2, "", ordered=False)
    # Both targets must still be scored, including a temporarily disabled method.
    assert [no for no, _ in written] == [2, 3]


def test_conflicting_legacy_draw(data_dir):
    from lottery import drawfile
    from lottery.games import get_game

    game = get_game("4x20")
    (data_dir / game.legacy[0]).write_text(
        "18.02.2026 23:22||12760||2,12,15,19,7,11,12,16\n"
    )
    assert drawfile.merge_legacy(game) == (0, 1)
    assert not drawfile.load_game_draws(game)
