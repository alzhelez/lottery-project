"""Experimental, past-only 4x20 forecasts. All calendar times are Moscow time."""

import json
from datetime import datetime, timedelta, timezone

import numpy as np

from .drawfile import parse_line
from .games import draws_path
from .prizes import mechanisms
from .rules import load_rules

MSK = timezone(timedelta(hours=3))
HOURS = (10, 12, 14, 16, 18, 22)
MIN_PAIRS = 200


def allowed(dt, schedule):
    return (
        dt.hour in HOURS
        and not (dt.minute or dt.second or dt.microsecond)
        and schedule.get(dt.strftime("%H:%M")) == "L"
    )


def validate(numbers):
    return len(numbers) == 2 and all(
        len(b) == len(set(b)) == 4 and all(type(n) is int and 1 <= n <= 20 for n in b)
        for b in numbers
    )


def verified(root, schedule, now):
    """Read only independently extracted observations, then compare with project."""
    rows = []
    issues = {}
    api = mechanisms("4x20")
    with draws_path("4x20").open(encoding="utf-8-sig") as src:
        archive = {}
        for line in src:
            draw = parse_line(line, (4, 4))
            if draw:
                archive[draw.no] = draw if draw.no not in archive else None
    for p in (root / "records").glob("*.json"):
        rec = json.loads(p.read_text(encoding="utf8"))
        no = int(p.stem)
        d = archive.get(no)
        if not d or not d.dt:
            issues[no] = "missing or duplicate archive entry"
            continue
        dt = d.dt.replace(tzinfo=MSK)
        if dt >= now:
            continue
        if (
            dt.hour not in HOURS
            or dt.minute
            or api.get(no, schedule.get(dt.strftime("%H:%M"))) != "L"
        ):
            issues[no] = "outside slots or conflicting mechanism"
        elif rec.get("error"):
            issues[no] = rec["error"]
        elif rec.get("game") != "4x20":
            issues[no] = "review game or rescan old recording"
        elif not validate(rec.get("numbers") or []):
            issues[no] = "review OCR"
        elif [sorted(b) for b in d.blocks] != [sorted(b) for b in rec["numbers"]]:
            issues[no] = "archive mismatch"
        elif len(rec.get("motion", [])) != 15 or not np.isfinite(rec["motion"]).all():
            issues[no] = "review motion"
        else:
            rows.append((dt, no, rec["motion"], rec["numbers"]))
    return sorted(rows), issues


def features(previous, target):
    hour = [int(target.hour == h) for h in HOURS]
    return np.array([1.0, *hour, *previous[2]], dtype=float)


def top(scores):
    return [
        sorted((np.argsort(-b, kind="stable")[:4] + 1).tolist())
        for b in scores.reshape(2, 20)
    ]


def score(a, b, x):
    # Regularized multi-output least squares around the uniform prior.
    return 0.2 + x @ np.linalg.solve(a, b)


def fit(rows, state=None):
    """Append to sufficient statistics if the verified prefix did not change."""
    keys = [
        [dt.isoformat(), no, list(motion), [list(b) for b in nums]]
        for dt, no, motion, nums in rows
    ]
    if state and state["rows"] == keys[: len(state["rows"])]:
        a, b, freq = map(np.array, (state["a"], state["b"], state["freq"]))
        start, metrics, count = (
            len(state["rows"]),
            list(state["metrics"]),
            state["pairs"],
        )
    else:
        size = len(features(rows[0], rows[0][0]))
        a, b = 50.0 * np.eye(size), np.zeros((size, 40))
        freq, start, metrics, count = np.zeros(40), 0, [], 0
    for i in range(start, len(rows)):
        dt, no, _, numbers = rows[i]
        y = np.array([float(n in block) for block in numbers for n in range(1, 21)])
        if i and timedelta(minutes=30) <= dt - rows[i - 1][0] <= timedelta(hours=24):
            x = features(rows[i - 1], dt)
            if count >= MIN_PAIRS:
                s = score(a, b, x)

                def hits(prediction, actual=numbers):
                    return sum(
                        len(set(u) & set(v)) for u, v in zip(top(prediction), actual)
                    )

                clock = score(a[:7, :7], b[:7], x[:7])
                metrics.append(
                    [no, hits(s), hits(freq), float(np.mean((s - y) ** 2)), hits(clock)]
                )
            a += np.outer(x, x)
            b += np.outer(x, y - 0.2)
            count += 1
        freq += y
    return {
        "rows": keys,
        "a": a.tolist(),
        "b": b.tolist(),
        "freq": freq.tolist(),
        "pairs": count,
        "metrics": metrics,
    }


def forecast(state, target, schedule):
    if not allowed(target, schedule) or state["pairs"] < MIN_PAIRS:
        raise ValueError("No confirmed slot or too few training pairs")
    last = state["rows"][-1]
    gap = target - datetime.fromisoformat(last[0])
    if not timedelta(minutes=30) <= gap <= timedelta(hours=36):
        raise ValueError("Stale or future observation")
    scores = score(np.array(state["a"]), np.array(state["b"]), features(last, target))
    return {
        "target": target.isoformat(),
        "last_video": last[1],
        "pairs": state["pairs"],
        "numbers": top(scores),
        "experimental": True,
        "outside_training_gap": gap > timedelta(hours=24),
    }


def schedule_times():
    return ((load_rules("4x20") or {}).get("schedule") or {}).get("times", {})
