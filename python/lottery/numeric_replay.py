"""Causal historical replay for numeric meta-model training.

For target draw N, all five binary-theory hypotheses are recomputed from
events strictly before N. Their masks are applied to the stored numeric method
forecasts for N. The actual result of N is attached only as the training label.
"""
from __future__ import annotations

from typing import Mapping

from .binary_analysis import ROWS, events_from_history, installation_for, predict, restore_missing_events
from .history import dec


SOURCE_BY_ROW = {
    "ФП": "final", "ЛМА": "analysis_best", "КМ": "analysis_consensus",
    "ПиХ": "chaos", "РБ": "godmode", "ЗС": "golden", "НВ": "least",
    "ФП2": "final_v2", "КМ2": "consensus_v2", "РБ2": "godmode_v2", "НВ2": "least_v2",
}
HYPOTHESIS_KEYS = ("5", "7", "10", "12", "14")


def _parse_actual(value: str) -> list[list[int]]:
    blocks = dec(value)
    if len(blocks) != 2 or any(len(block) != 4 or len(set(block)) != 4 for block in blocks):
        raise ValueError("Numeric meta-model requires actual results with exactly four numbers in each of two blocks")
    return [sorted(block) for block in blocks]


def replay_numeric_draws(history: Mapping, *, start_no: int | None = None,
                         progress=None) -> list[dict]:
    """Replay each eligible historical target with a strictly earlier binary history."""
    if history.get("version") != 1:
        raise ValueError("Unsupported prediction-history version")
    block_specs = history.get("blocks") or []
    if len(block_specs) != 2:
        raise ValueError("Numeric meta-model supports games with exactly two number blocks")
    domains = [
        list(range(int(spec["lo"]), int(spec["hi"]) + 1))
        for spec in block_specs
    ]
    draw_nos = list(map(int, history.get("draws", {}).get("nos") or []))
    actuals = dict(zip(draw_nos, history.get("draws", {}).get("actual") or []))
    source_maps = {
        source: {int(no): value for no, value in zip(item.get("nos") or [], item.get("numbers") or [])}
        for source, item in (history.get("sources") or {}).items()
    }
    events = restore_missing_events(events_from_history(history))
    event_by_no = {event.draw_no: event for event in events}
    eligible = [no for no in sorted(draw_nos) if (start_no is None or no >= start_no)]
    output = []
    calibration: list[dict] = []
    prior_events = []
    event_cursor = 0
    for index, draw_no in enumerate(eligible):
        try:
            actual = _parse_actual(actuals[draw_no])
        except (KeyError, TypeError, ValueError):
            continue
        installation = installation_for(draw_no)
        while event_cursor < len(events) and events[event_cursor].draw_no < draw_no:
            prior_events.append(events[event_cursor])
            event_cursor += 1
        # Five ready-made masks are recomputed without the target draw.
        result = predict(prior_events, draw_no, installation, calibration)
        numeric_by_hypothesis = {key: [set(), set()] for key in HYPOTHESIS_KEYS}
        for row in ROWS:
            source = SOURCE_BY_ROW[row]
            encoded = source_maps.get(source, {}).get(draw_no)
            row_prediction = result.final_predictions.get(row)
            if encoded is None or row_prediction is None:
                continue
            try:
                method_blocks = dec(encoded)
            except (TypeError, ValueError):
                continue
            if len(method_blocks) != 2 or any(len(block) != 4 or len(set(block)) != 4 for block in method_blocks):
                continue
            for key in HYPOTHESIS_KEYS:
                bits = row_prediction[key].bits
                for block_index in range(2):
                    ordered = sorted(method_blocks[block_index])
                    for bit in range(4):
                        if bits[block_index * 4 + bit] == "1":
                            numeric_by_hypothesis[key][block_index].add(ordered[bit])
        predictions = {
            key: [sorted(block) for block in blocks]
            for key, blocks in numeric_by_hypothesis.items()
        }
        # A draw is useful only when the full set of five numeric hypotheses was
        # replayed and each has a valid two-block shape (variable set sizes allowed).
        if any(len(predictions[key]) != 2 for key in HYPOTHESIS_KEYS):
            continue
        output.append({
            "draw_no": draw_no, "installation": installation,
            "predictions": predictions, "actual": actual, "domain": domains,
        })
        # Calibrate hypothesis 14 only after scoring the current target. These
        # records therefore become available to later draws, never to this one.
        event = event_by_no.get(draw_no)
        if event is not None:
            for row in ROWS:
                observed = event.rows.get(row)
                raw = result.raw_predictions.get(row, {})
                if observed is None or row in event.restored_rows or any(key not in raw for key in ("10", "12", "7", "5")):
                    continue
                calibration.append({
                    "draw_no": draw_no, "row": row, "installation": installation,
                    "actual": observed,
                    "probabilities": {key: list(raw[key].bit_probabilities)
                                      for key in ("10", "12", "7", "5")},
                })
        if progress and (index == len(eligible) - 1 or (index + 1) % 25 == 0):
            progress(index + 1, len(eligible))
    return output


def calibration_before(history: Mapping, target_draw: int) -> list[dict]:
    """Rebuild the causal H14 calibration stream strictly before target_draw."""
    events = restore_missing_events(events_from_history(history))
    calibration: list[dict] = []
    prior = []
    for event in events:
        if event.draw_no >= target_draw:
            break
        result = predict(prior, event.draw_no, event.installation, calibration)
        prior.append(event)
        for row in ROWS:
            observed = event.rows.get(row)
            raw = result.raw_predictions.get(row, {})
            if observed is None or any(key not in raw for key in ("10", "12", "7", "5")):
                continue
            calibration.append({
                "draw_no": event.draw_no, "row": row, "installation": event.installation,
                "actual": observed,
                "probabilities": {key: list(raw[key].bit_probabilities)
                                  for key in ("10", "12", "7", "5")},
            })
    return calibration
