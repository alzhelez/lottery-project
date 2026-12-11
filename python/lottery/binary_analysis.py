"""Causal binary forecasting engine for the five digital-theory hypotheses.

The module is deliberately independent from the web/API layer. Values are eight
binary characters (four before and four after '/'). None is missing data; the
all-zero value is a real observation. Events must be supplied in chronological
order and contain only information available at that point in time.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from math import exp, prod
from typing import Iterable, Mapping, Sequence

ROWS = ("ФП", "ЛМА", "КМ", "ПиХ", "РБ", "ЗС", "НВ", "ФП2", "КМ2", "РБ2", "НВ2")
INSTALLATION_CYCLE = (
    "U1", "U2", "U2", "U1", "U2", "U2", "U1", "U2", "U2", "U1",
    "U2", "U2", "U1", "U2", "U2", "U2", "U2", "U2", "U1", "U2",
)
INSTALLATION_START = 14689
MAX_FULL_ZERO_ROWS = 5
BITS = 8


def installation_for(draw_no: int, start_no: int = INSTALLATION_START) -> str:
    """Installation schedule from start_no; pre-start draws are explicitly legacy."""
    if draw_no < start_no:
        return "LEGACY"
    return INSTALLATION_CYCLE[(draw_no - start_no) % len(INSTALLATION_CYCLE)]


def encode_hit_mask(numbers: str, actual: str) -> str | None:
    """Encode historical picks as hit/miss bits; supports exactly two four-number blocks."""
    predicted = numbers.split("|")
    drawn = actual.split("|")
    if len(predicted) != 2 or len(drawn) != 2:
        return None
    blocks = []
    for picks, results in zip(predicted, drawn):
        values = [int(value) for value in picks.split(",") if value]
        actual_values = {int(value) for value in results.split(",") if value}
        if len(values) != 4 or len(set(values)) != 4:
            return None
        blocks.append("".join("1" if value in actual_values else "0"
                              for value in sorted(values)))
    return "".join(blocks)


def events_from_history(payload: Mapping, start_no: int | None = None) -> list["DrawEvent"]:

    """Convert data/history/<game>.json to causal eight-bit events.

    Each source row is the hit/miss mask for that method's four picks in each of
    two blocks. Unsupported game formats and absent method predictions stay None.
    """
    if payload.get("version") != 1:
        raise ValueError("Unsupported prediction-history version")
    draw_data = payload.get("draws") or {}
    draw_nos = draw_data.get("nos") or []
    actuals = draw_data.get("actual") or []
    if len(draw_nos) != len(actuals):
        raise ValueError("History draw numbers and actual results have different lengths")
    actual_by_no = dict(zip(draw_nos, actuals))
    source_by_no = {}
    for source, values in (payload.get("sources") or {}).items():
        source_by_no[source] = dict(zip(values.get("nos") or [], values.get("numbers") or []))
    source_map = {
        "ФП": "final", "ЛМА": "analysis_best", "КМ": "analysis_consensus",
        "ПиХ": "chaos", "РБ": "godmode", "ЗС": "golden", "НВ": "least",
        "ФП2": "final_v2", "КМ2": "consensus_v2", "РБ2": "godmode_v2", "НВ2": "least_v2",
    }
    events = []
    for draw_no in sorted(draw_nos):
        if start_no is not None and int(draw_no) < int(start_no):
            continue
        actual = actual_by_no.get(draw_no)
        rows = {}
        for row, source in source_map.items():
            numbers = source_by_no.get(source, {}).get(draw_no)
            rows[row] = encode_hit_mask(numbers, actual) if numbers is not None and actual is not None else None
        events.append(DrawEvent(int(draw_no), installation_for(int(draw_no)), rows))
    return events


def validate_value(value: str | None) -> str | None:
    """Validate a full 8-bit value. None is missing; '00000000' is a valid value."""
    if value is None:
        return None
    value = value.replace("/", "")
    if len(value) != BITS or any(bit not in "01" for bit in value):
        raise ValueError(f"Expected eight bits or None, got {value!r}")
    return value


def format_value(value: str) -> str:
    value = validate_value(value)
    assert value is not None
    return value[:4] + "/" + value[4:]


def hamming(a: str, b: str) -> int:
    return sum(x != y for x, y in zip(a, b))


def ones(value: str) -> int:
    return value.count("1")


@dataclass(frozen=True)
class DrawEvent:
    draw_no: int
    installation: str
    rows: Mapping[str, str | None]
    restored_rows: tuple[str, ...] = ()


@dataclass
class ModelPrediction:
    bits: str
    bit_probabilities: list[float]
    zero_probability: float
    diagnostics: dict = field(default_factory=dict)


@dataclass
class EngineResult:
    draw_no: int
    installation: str
    raw_predictions: dict[str, dict[str, ModelPrediction]]
    final_predictions: dict[str, dict[str, ModelPrediction]]
    zero_limiter: dict


def _row_history_window(history: Sequence[DrawEvent], row: str,
                         installation: str, max_transitions: int = 1000) -> list[DrawEvent]:
    """Keep enough context for the last N valid adjacent transitions of one row."""
    stream = [event for event in history if event.installation == installation]
    if len(stream) < 2:
        return stream
    found = 0
    start = 0
    for index in range(len(stream) - 2, -1, -1):
        left = validate_value(stream[index].rows.get(row))
        right = validate_value(stream[index + 1].rows.get(row))
        if left is not None and right is not None:
            found += 1
            if found >= max_transitions:
                start = index
                break
    return stream[start:]


class _RestorationContext:
    """Bounded row history with incrementally maintained derived transitions."""
    def __init__(self, events: Sequence[DrawEvent], row: str, installation: str):
        from collections import deque
        self.row = row
        self.installation = installation
        self._items: list[DrawEvent] = []
        self._start = 0
        self._valid_events = deque()
        self._transitions = deque()
        self._valid_cache = None
        self._transition_cache = None
        for event in events:
            self.append(event)

    def __len__(self):
        return len(self._items) - self._start

    def __iter__(self):
        return iter(self._items[self._start:])

    def __getitem__(self, index):
        if isinstance(index, slice):
            return self._items[self._start:][index]
        size = len(self)
        if index < 0:
            index += size
        if index < 0 or index >= size:
            raise IndexError("restoration context index out of range")
        return self._items[self._start + index]

    @property
    def valid_events(self):
        if self._valid_cache is None:
            self._valid_cache = list(self._valid_events)
        return self._valid_cache

    @property
    def transitions(self):
        if self._transition_cache is None:
            self._transition_cache = list(self._transitions)
        return self._transition_cache

    @property
    def transition_count(self):
        return len(self._transitions)

    def append(self, event: DrawEvent) -> None:
        value = validate_value(event.rows.get(self.row))
        if len(self):
            previous = self[-1]
            previous_value = validate_value(previous.rows.get(self.row))
            if previous_value is not None and value is not None:
                self._transitions.append((previous, previous_value, event, value))
        if value is not None:
            self._valid_events.append((event, value))
        self._items.append(event)
        self._valid_cache = None
        self._transition_cache = None

    def popleft(self) -> DrawEvent:
        if not len(self):
            raise IndexError("pop from empty restoration context")
        event = self[0]
        if self._valid_events and self._valid_events[0][0] is event:
            self._valid_events.popleft()
        if self._transitions and self._transitions[0][0] is event:
            self._transitions.popleft()
        self._start += 1
        self._valid_cache = None
        self._transition_cache = None
        if self._start >= 2048:
            del self._items[:self._start]
            self._start = 0
        return event




def restore_missing_events(events: Sequence[DrawEvent], *,
                           prior_events: Sequence[DrawEvent] = (),
                           progress=None) -> list[DrawEvent]:
    """Restore missing masks using bounded rolling contexts.

    Each row retains exactly the suffix needed for its latest 1,000 valid
    adjacent transitions. This is equivalent to _row_history_window(), but
    avoids filtering and rescanning the complete installation history for
    every missing row in every event.
    """
    prior_by_installation: dict[str, list[DrawEvent]] = {}
    valid_counts: dict[str, dict[str, int]] = {}
    for prior in sorted(prior_events, key=lambda item: item.draw_no):
        prior_by_installation.setdefault(prior.installation, []).append(prior)
        counts = valid_counts.setdefault(prior.installation, {row: 0 for row in ROWS})
        for row in ROWS:
            if validate_value(prior.rows.get(row)) is not None:
                counts[row] += 1

    contexts: dict[str, dict[str, _RestorationContext]] = {}
    transition_counts: dict[str, dict[str, int]] = {}
    for installation, stream in prior_by_installation.items():
        contexts[installation] = {
            row: _RestorationContext(
                _row_history_window(stream, row, installation), row, installation
            )
            for row in ROWS
        }
        transition_counts[installation] = {
            row: contexts[installation][row].transition_count for row in ROWS
        }

    def append_to_contexts(event: DrawEvent) -> None:
        installation = event.installation
        row_contexts = contexts.setdefault(
            installation, {
                row: _RestorationContext((), row, installation) for row in ROWS
            }
        )
        counts = transition_counts.setdefault(
            installation, {row: 0 for row in ROWS}
        )
        for row in ROWS:
            window = row_contexts[row]
            window.append(event)
            counts[row] = window.transition_count
            while counts[row] > 1000:
                window.popleft()
                counts[row] = window.transition_count
            # _row_history_window starts at the left endpoint of the
            # 1,000th most recent valid transition, not at an earlier gap.
            while (counts[row] == 1000 and len(window) >= 2
                   and not _valid_row_transition(window[0], window[1], row)):
                window.popleft()
                counts[row] = len(window.transitions)

    restored_history: list[DrawEvent] = []
    ordered_events = sorted(events, key=lambda item: item.draw_no)
    for event_index, event in enumerate(ordered_events, start=1):
        if progress and (event_index == 1 or event_index % 100 == 0
                         or event_index == len(ordered_events)):
            progress(event_index, len(ordered_events), event.draw_no)
        rows = dict(event.rows)
        restored = list(event.restored_rows)
        row_contexts = contexts.setdefault(
            event.installation, {
                row: _RestorationContext((), row, event.installation) for row in ROWS
            }
        )
        row_counts = valid_counts.setdefault(
            event.installation, {row: 0 for row in ROWS}
        )
        if event.installation != "LEGACY" or restored_history or prior_events:
            for row in ROWS:
                if rows.get(row) is not None or row_counts[row] < 5:
                    continue
                prior = row_contexts[row]
                candidates = [
                    hypothesis_10(prior, row, event.installation),
                    hypothesis_12(prior, row, event.installation),
                    hypothesis_7(prior, row, event.installation),
                    hypothesis_5(prior, row, event.installation),
                ]
                reliable = [
                    prediction.bits for prediction in candidates
                    if not prediction.diagnostics.get("fallback", False)
                    and not prediction.diagnostics.get("fallback_used", False)
                ]
                counts = Counter(reliable)
                if counts and max(counts.values()) >= 3:
                    rows[row] = max(counts, key=counts.get)
                    restored.append(row)

        restored_event = DrawEvent(
            event.draw_no, event.installation, rows, tuple(sorted(set(restored)))
        )
        restored_history.append(restored_event)
        append_to_contexts(restored_event)
        for row in ROWS:
            if validate_value(restored_event.rows.get(row)) is not None:
                row_counts[row] += 1
    return restored_history


def _valid_row_transition(left: DrawEvent, right: DrawEvent, row: str) -> bool:
    return (validate_value(left.rows.get(row)) is not None
            and validate_value(right.rows.get(row)) is not None)


def _events(history: Sequence[DrawEvent], row: str, installation: str,
            window: int | None = None) -> list[tuple[DrawEvent, str]]:
    """Available non-missing values for one row; useful for modes, not transitions."""
    if (isinstance(history, _RestorationContext)
            and history.row == row and history.installation == installation):
        out = history.valid_events
        return out[-window:] if window else out
    out = []
    for event in history:
        if event.installation != installation:
            continue
        value = validate_value(event.rows.get(row))
        if value is not None:
            out.append((event, value))
    return out[-window:] if window else out


def _adjacent_transitions(history: Sequence[DrawEvent], row: str,
                          installation: str) -> list[tuple[DrawEvent, str, DrawEvent, str]]:
    """Transitions only across neighboring installation events with both row values present."""
    if (isinstance(history, _RestorationContext)
            and history.row == row and history.installation == installation):
        return history.transitions
    stream = [event for event in history if event.installation == installation]
    out = []
    for before, after in zip(stream, stream[1:]):
        left = validate_value(before.rows.get(row))
        right = validate_value(after.rows.get(row))
        if left is not None and right is not None:
            out.append((before, left, after, right))
    return out


def _mode(values: Sequence[str], fallback: str = "00000000") -> str:
    if not values:
        return fallback
    counts = Counter(values)
    best = max(counts.values())
    # Most recent wins ties.
    return next(value for value in reversed(values) if counts[value] == best)


def _bit_probs(values: Sequence[str]) -> list[float]:
    if not values:
        return [0.5] * BITS
    return [(sum(v[i] == "1" for v in values) + 1) / (len(values) + 2)
            for i in range(BITS)]


def _prediction(bits: str, probs: Sequence[float], **diagnostics) -> ModelPrediction:
    return ModelPrediction(bits, list(probs), prod(1.0 - float(p) for p in probs), diagnostics)


def hypothesis_10(history: Sequence[DrawEvent], row: str, installation: str,
                  window: int = 1000) -> ModelPrediction:
    """Markov bit dependency with Laplace smoothing and the specified 1.2 baseline."""
    transitions_all = _adjacent_transitions(history, row, installation)
    transitions = [(a, b) for _, a, _, b in transitions_all[-window:]]
    seq = _events(history, row, installation)
    current = seq[-1][1] if seq else None
    probs, bits, counts = [], [], []
    for bit in range(BITS):
        n00 = n01 = n10 = n11 = n1 = n = 0
        for before, after in transitions:
            x, y = before[bit], after[bit]
            n += 1
            n1 += y == "1"
            if x == "0" and y == "0": n00 += 1
            elif x == "0" and y == "1": n01 += 1
            elif x == "1" and y == "0": n10 += 1
            else: n11 += 1
        base = (n1 + 1) / (n + 2)
        if current is None:
            p = base
            last = "0"
        else:
            last = current[bit]
            p = ((n01 + 1) / (n00 + n01 + 2) if last == "0"
                 else (n11 + 1) / (n10 + n11 + 2))
        probs.append(p)
        bits.append("1" if p >= 1.2 * base else "0")
        counts.append({"00": n00, "01": n01, "10": n10, "11": n11,
                       "baseline": base, "last": last})
    value = "".join(bits)
    return _prediction(value, probs, transitions=len(transitions), bit_counts=counts,
                       fallback=not bool(transitions))


def hypothesis_7(history: Sequence[DrawEvent], row: str, installation: str,
                 transition_window: int = 300, fallback_window: int = 5) -> ModelPrediction:
    """Strict full-state continuation; only adjacent available events can form a pair."""
    seq = _events(history, row, installation)
    current = seq[-1][1] if seq else None
    pairs = _adjacent_transitions(history, row, installation)[-transition_window:]
    matches = [(before.draw_no, after_value) for before, before_value, _, after_value
               in pairs if current is not None and before_value == current]
    if matches:
        counts = Counter(value for _, value in matches)
        best = max(counts.values())
        selected = next(value for _, value in reversed(matches) if counts[value] == best)
        support = counts[selected]
        fallback = False
    else:
        selected = _mode([v for _, v in seq[-fallback_window:]])
        support = 0
        fallback = True
    probs = [1.0 if selected[i] == "1" else 0.0 for i in range(BITS)]
    return _prediction(selected, probs, transition_matches=len(matches), support=support,
                       fallback_used=fallback)


def hypothesis_12(history: Sequence[DrawEvent], row: str, installation: str,
                  top_k: int = 30, search_window: int = 1000,
                  half_life: float = 200.0,
                  peer_distance_cache: dict | None = None) -> ModelPrediction:
    """Similarity-weighted historical analogue model over full 8-bit states."""
    own = _events(history, row, installation)
    if not own:
        return _prediction("00000000", [0.5] * BITS, similar_cases=0, fallback=True)
    current_event, current_value = own[-1]
    candidates = []
    all_transitions = _adjacent_transitions(history, row, installation)
    transitions = [item for item in all_transitions
                   if item[0].draw_no < current_event.draw_no and item[2].draw_no <= current_event.draw_no]
    previous_by_draw = {after.draw_no: before_value
                        for before, before_value, after, _after_value in all_transitions}
    previous_current = previous_by_draw.get(current_event.draw_no)
    activity_now = ones(current_value) + (ones(previous_current) if previous_current is not None else 0)
    for prev_event, prev_value, target_event, target_value in transitions[-search_window:]:
        d1 = hamming(current_value, prev_value) / 8
        previous_value = previous_by_draw.get(prev_event.draw_no)
        activity_old = ones(prev_value) + (ones(previous_value) if previous_value is not None else 0)
        d2 = abs(activity_now - activity_old) / 16
        pair_key = (current_event.draw_no, prev_event.draw_no)
        peer_distances_by_row = (
            peer_distance_cache.get(pair_key) if peer_distance_cache is not None else None
        )
        if peer_distances_by_row is None:
            peer_distances_by_row = {}
            for peer in ROWS:
                a = validate_value(current_event.rows.get(peer))
                b = validate_value(prev_event.rows.get(peer))
                if a is not None and b is not None:
                    peer_distances_by_row[peer] = hamming(a, b) / 8
            if peer_distance_cache is not None:
                peer_distance_cache[pair_key] = peer_distances_by_row
        peer_distances = [
            distance for peer, distance in peer_distances_by_row.items() if peer != row
        ]
        if len(peer_distances) < 5:
            continue
        d3 = sum(peer_distances) / len(peer_distances)
        distance = 0.35 * d1 + 0.25 * d2 + 0.40 * d3
        age = max(0, current_event.draw_no - target_event.draw_no)
        weight = exp(-distance) * (2 ** (-age / half_life))
        candidates.append((distance, age, weight, target_value))
    candidates.sort(key=lambda item: (item[0], item[1]))
    selected = candidates[:top_k]
    if not selected:
        fallback_values = [v for _, v in own[-50:]]
        value = _mode(fallback_values)
        probs = _bit_probs(fallback_values)
        return _prediction(value, probs, similar_cases=0, fallback=True)
    total = sum(item[2] for item in selected)
    support: dict[str, float] = {}
    for _, _, weight, value in selected:
        support[value] = support.get(value, 0.0) + weight
    value = max(support, key=support.get)
    probs = [sum(w for _, _, w, v in selected if v[i] == "1") / total
             for i in range(BITS)]
    return _prediction(value, probs, similar_cases=len(selected),
                       confidence=support[value] / total, fallback=False)


def hypothesis_5(history: Sequence[DrawEvent], row: str, installation: str,
                 window: int = 1000, min_samples: int = 20,
                 peer_activity_cache: dict | None = None) -> ModelPrediction:
    """Cross-row bit synchronization with activity buckets and H10 fallback."""
    transitions = _adjacent_transitions(history, row, installation)[-window:]
    own_history = _events(history, row, installation)
    current_event = own_history[-1][0] if own_history else None
    if peer_activity_cache is None:
        peer_activity_cache = {}

    def peer_activity(event: DrawEvent) -> tuple[int, tuple[int, ...]]:
        cached = peer_activity_cache.get(event.draw_no) if peer_activity_cache is not None else None
        if cached is not None:
            return cached
        values = [
            value for peer in ROWS
            if (value := validate_value(event.rows.get(peer))) is not None
        ]
        result = (
            len(values),
            tuple(sum(value[bit] == "1" for value in values) for bit in range(BITS)),
        )
        if peer_activity_cache is not None:
            peer_activity_cache[event.draw_no] = result
        return result

    probs, bits, supports = [], [], []
    for bit in range(BITS):
        samples = []
        for before, own_before, _after, own_after in transitions:
            peer_count, peer_ones = peer_activity(before)
            if peer_count - 1 < 5:
                continue
            activity = peer_ones[bit] - int(own_before[bit] == "1")
            bucket = 0 if activity == 0 else 1 if activity <= 2 else 2 if activity <= 4 else 3
            samples.append((own_before[bit], bucket, own_after[bit]))
        if current_event is None:
            fallback = hypothesis_10(history, row, installation, window)
            return _prediction(fallback.bits, fallback.bit_probabilities,
                               fallback_used=True, reason="insufficient current peer rows",
                               support_counts=supports)
        current_own = own_history[-1][1][bit]
        peer_count, peer_ones = peer_activity(current_event)
        if peer_count - 1 < 5:
            fallback = hypothesis_10(history, row, installation, window)
            return _prediction(fallback.bits, fallback.bit_probabilities,
                               fallback_used=True, reason="insufficient current peer rows",
                               support_counts=supports)
        activity = peer_ones[bit] - int(current_own == "1")
        bucket = 0 if activity == 0 else 1 if activity <= 2 else 2 if activity <= 4 else 3
        matching = [target for own_bit, peer_bucket, target in samples
                    if own_bit == current_own and peer_bucket == bucket]
        if len(matching) < min_samples:
            fallback = hypothesis_10(history, row, installation, window)
            return _prediction(fallback.bits, fallback.bit_probabilities,
                               fallback_used=True, reason="insufficient matching contexts",
                               support_counts=supports)
        # Global bit baseline is the prior; the context-specific sample supplies
        # the synchronization likelihood. Using the same sample for both would
        # algebraically collapse the smoothed estimate back to its own baseline.
        all_targets = [target for _own, _bucket, target in samples]
        global_n1, global_n = sum(y == "1" for y in all_targets), len(all_targets)
        p_base = (global_n1 + 1) / (global_n + 2)
        n1, n = sum(y == "1" for y in matching), len(matching)
        p_sync = (n1 + 10 * p_base) / (n + 10)
        probs.append(p_sync)
        bits.append("1" if p_sync >= max(1.2 * p_base, p_base + 0.03) else "0")
        supports.append(n)
    value = "".join(bits)
    return _prediction(value, probs, fallback_used=False, support_counts=supports)


def _brier_weights(calibration: Sequence[Mapping[str, object]], row: str,
                   installation: str, bit: int, limit: int = 50) -> dict[str, float]:
    models = ("10", "12", "7", "5")
    records = [r for r in calibration if r.get("row") == row and
               r.get("installation") == installation][-limit:]
    if len(records) < 20:
        return {m: 0.25 for m in models}
    scores = {}
    for model in models:
        errors = []
        for record in records:
            probs = record.get("probabilities", {}).get(model)
            actual = validate_value(record.get("actual"))
            if probs is not None and actual is not None and len(probs) > bit:
                errors.append((float(probs[bit]) - int(actual[bit])) ** 2)
        scores[model] = sum(errors) / len(errors) if errors else 1.0
    raw = {m: exp(-8 * scores[m]) for m in models}
    total = sum(raw.values())
    return {m: value / total for m, value in raw.items()}


def hypothesis_14(predictions: Mapping[str, ModelPrediction], calibration: Sequence[Mapping[str, object]],
                  row: str, installation: str) -> ModelPrediction:
    """Adaptive ensemble with independent Brier weights per bit, row, and installation."""
    weights_by_bit = [
        _brier_weights(calibration, row, installation, bit) for bit in range(BITS)
    ]
    probs = [
        sum(weights_by_bit[bit][model] * predictions[model].bit_probabilities[bit]
            for model in ("10", "12", "7", "5"))
        for bit in range(BITS)
    ]
    value = "".join("1" if p >= 0.5 else "0" for p in probs)
    return _prediction(value, probs, weights_by_bit=weights_by_bit,
                       calibration_samples=sum(1 for r in calibration
                           if r.get("row") == row and r.get("installation") == installation))


def _limit_zeros(predictions: dict[str, ModelPrediction], max_zeros: int = MAX_FULL_ZERO_ROWS) -> dict:
    zero_rows = [row for row, pred in predictions.items() if pred.bits == "00000000"]
    if len(zero_rows) <= max_zeros:
        return {"raw_zero_rows": zero_rows, "limited_rows": [], "max_full_zero_rows": max_zeros}
    ranked = sorted(zero_rows, key=lambda row: predictions[row].zero_probability, reverse=True)
    keep = set(ranked[:max_zeros])
    changed = []
    for row in zero_rows:
        if row in keep:
            continue
        pred = predictions[row]
        # Closest non-zero bit vector: activate the bit with the highest probability.
        bit = max(range(BITS), key=lambda i: pred.bit_probabilities[i])
        bits = list(pred.bits)
        bits[bit] = "1"
        pred.bits = "".join(bits)
        pred.zero_probability = 0.0
        pred.diagnostics = {**pred.diagnostics, "zero_limiter_applied": True,
                            "limiter_reason": "more than five full-zero rows"}
        changed.append(row)
    return {"raw_zero_rows": zero_rows, "limited_rows": changed,
            "max_full_zero_rows": max_zeros}


def predict(history: Sequence[DrawEvent], target_draw: int, installation: str,
            calibration: Sequence[Mapping[str, object]] = (),
            row_names: Iterable[str] = ROWS,
            row_histories: Mapping[str, Sequence[DrawEvent]] | None = None,
            peer_activity_cache: dict[int, tuple[int, tuple[int, ...]]] | None = None,
            raw_only: bool = False) -> EngineResult:
    """Predict all rows for one target; target outcomes must not be present in history."""
    prior = [event for event in history if event.draw_no < target_draw]
    rows_to_predict = tuple(row_names)
    raw: dict[str, dict[str, ModelPrediction]] = {}
    final: dict[str, dict[str, ModelPrediction]] = {}
    calibration_by_row: dict[str, list[Mapping[str, object]]] = {row: [] for row in rows_to_predict}
    for record in calibration:
        if (int(record.get("draw_no", 0)) < target_draw
                and record.get("installation") == installation
                and record.get("row") in calibration_by_row):
            calibration_by_row[str(record["row"])].append(record)
    # H12 compares the same pairs of installation events for multiple rows.
    # Cache peer-to-peer distances per event pair once per target prediction.
    h12_peer_distance_cache: dict[tuple[int, int], dict[str, float]] = {}
    h5_peer_activity_cache = (
        peer_activity_cache if peer_activity_cache is not None else {}
    )
    for row in rows_to_predict:
        row_prior = row_histories.get(row, prior) if row_histories is not None else prior
        h10 = hypothesis_10(row_prior, row, installation)
        h12 = hypothesis_12(
            row_prior, row, installation,
            peer_distance_cache=h12_peer_distance_cache,
        )
        h7 = hypothesis_7(row_prior, row, installation)
        h5 = hypothesis_5(
            row_prior, row, installation,
            peer_activity_cache=h5_peer_activity_cache,
        )
        models = {"10": h10, "12": h12, "7": h7, "5": h5}
        if raw_only:
            # Historical calibration consumes only causal raw probabilities;
            # H14, final copies, and cross-row zero limiting are not inputs.
            raw[row] = models
            continue
        # H14 uses only the latest 50 causal calibration records per row/setup.
        h14 = hypothesis_14(models, calibration_by_row[row][-50:], row, installation)
        raw[row] = {**models, "14": h14}
        final[row] = {key: ModelPrediction(value.bits, list(value.bit_probabilities),
                                           value.zero_probability, dict(value.diagnostics))
                      for key, value in raw[row].items()}
    if raw_only:
        return EngineResult(target_draw, installation, raw, {}, {})
    limiter = {}
    for key in ("10", "12", "7", "5", "14"):
        limiter[key] = _limit_zeros({row: final[row][key] for row in final})
    return EngineResult(target_draw, installation, raw, final, limiter)
