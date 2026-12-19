import json
from datetime import datetime, timedelta

import numpy as np
import pytest
from lottery.video_model import HOURS, MSK, allowed, fit, forecast, validate, verified
from video4x20 import due

SCHEDULE = {f"{h}:00": "L" for h in HOURS}
BASE = datetime(2026, 1, 1, 10, tzinfo=MSK)


def rows(n):
    rng = np.random.default_rng(42)
    return [
        (
            BASE + timedelta(days=i // 6, hours=HOURS[i % 6] - 10),
            i,
            rng.random(15).tolist(),
            [(rng.choice(20, 4, replace=False) + 1).tolist() for _ in range(2)],
        )
        for i in range(n)
    ]


def test_slots():
    for h in HOURS:
        dt = BASE.replace(hour=h)
        for seconds in (600, 720, 900):
            assert due(dt - timedelta(seconds=seconds)) == dt
        for seconds in (599, 901, 0):
            assert due(dt - timedelta(seconds=seconds)) is None
        assert allowed(dt, SCHEDULE)
        assert not allowed(dt, {f"{h}:00": "R"})
    assert not allowed(BASE.replace(hour=20), {"20:00": "L"})


def test_append_and_correction():
    data = rows(220)
    state = fit(data)
    assert state == fit(data, fit(data[:210]))
    assert state == fit(data, state)
    assert state["metrics"][0][0] == 201
    assert len(state["metrics"]) == 19
    assert state["metrics"][:9] == fit(data[:210])["metrics"]
    target = rows(221)[-1][0]
    assert validate(forecast(state, target, SCHEDULE)["numbers"])
    with pytest.raises(ValueError):
        forecast(state, data[-1][0], SCHEDULE)
    with pytest.raises(ValueError):
        forecast(state, target, {})
    with pytest.raises(ValueError):
        forecast(state, target + timedelta(days=3), SCHEDULE)
    data[8][2][0] += 1
    assert fit(data, state) == fit(data)


def test_archive_checks(tmp_path, data_dir):
    records = tmp_path / "records"
    records.mkdir()
    lines = []
    for no, h in enumerate((10, 12, 14, 16, 18, 22)):
        lines.append(f"01.01.2026 {h}:00||{no}||1,2,3,4||1,6,7,8")
        numbers = [[4, 3, 2, 1], [1, 6, 7, 8]]
        if no == 1:
            numbers.reverse()
        if no == 2:
            numbers[0][0] = 1
        (records / f"{no}.json").write_text(
            json.dumps({"game": "4x20", "numbers": numbers, "motion": [1.0] * 15})
        )
    (data_dir / "draws" / "draws_4x20.txt").write_text("\n".join(lines))
    good, bad = verified(
        tmp_path, dict(SCHEDULE, **{"16:00": "R"}), BASE.replace(hour=18)
    )
    assert [r[1] for r in good] == [0]
    assert set(bad) == {1, 2, 3}


def test_motion_bounds():
    pytest.importorskip("cv2")
    from lottery.video_capture import bounds

    assert bounds([0] * 17 + [1] * 32 + [0] * 16, 0.1) == (2, 6)
    with pytest.raises(ValueError):
        bounds([0] * 33 + [1] + [0] * 22, 0.1)


def test_zip_audit(tmp_path):
    from zipfile import ZipFile

    from lottery.video_audit import audit

    path = tmp_path / "backup.zip"
    e = {
        "draw_date": "01.01.2026 10:00",
        "made_at": "2026-01-01T09:45:00",
        "source": "final",
        "draw_no": 1,
        "numbers": [[1, 2, 3, 4], [5, 6, 7, 8]],
        "actual": [[5, 6, 7, 8], [1, 2, 3, 4]],
        "hits": 8,
        "status": "checked",
    }
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "journal/4x20.json", json.dumps({"game": "4x20", "entries": [e]})
        )
    report = audit(path)
    assert report["methods"]["live/final"]["mean"] == 0
    assert report["checks"]["incorrect_hits"] == 1


def test_scheduled_output(tmp_path, data_dir, monkeypatch):
    import video4x20

    records = tmp_path / "records"
    records.mkdir()
    lines = []
    data = rows(222)
    for dt, no, motion, nums in data:
        blocks = "||".join(",".join(map(str, b)) for b in nums)
        lines.append(f"{dt:%d.%m.%Y %H:%M}||{no}||{blocks}")
        (records / f"{no}.json").write_text(
            json.dumps({"game": "4x20", "numbers": nums, "motion": motion})
        )
    (data_dir / "draws" / "draws_4x20.txt").write_text("\n".join(lines))
    target = data[220][0]

    class Clock:
        @staticmethod
        def now(tz):
            return target - timedelta(minutes=12)

    monkeypatch.setattr(video4x20, "datetime", Clock)
    monkeypatch.setattr(video4x20, "schedule_times", lambda: SCHEDULE)
    video4x20.tick(tmp_path)
    path = next((tmp_path / "forecasts").glob("*.json"))
    result = json.loads(path.read_text())
    assert result["last_video"] == 219
    assert result["pairs"] == 219
    assert validate(result["numbers"])
    monkeypatch.setattr(video4x20, "train", lambda *args: pytest.fail("duplicate"))
    video4x20.tick(tmp_path)


def test_tomorrow_keeps_earlier_predictions_when_one_slot_unavailable():
    from video4x20 import next_day_preview
    data = rows(217)
    now = data[-1][0] + timedelta(minutes=5)
    result = next_day_preview(fit(data), now, {**SCHEDULE, "22:00": "R"})
    assert len(result["preview"]) == 5
    assert len(result["skipped"]) == 1
    assert not result["preview"][0]["outside_training_gap"]
    assert result["preview"][-1]["outside_training_gap"]
