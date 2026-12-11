"""Causal historical replay for numeric meta-model training.

For target draw N, all five binary-theory hypotheses are recomputed from
events strictly before N. Their masks are applied to the stored numeric method
forecasts for N. The actual result of N is attached only as the training label.
"""
from __future__ import annotations

from typing import Mapping
import hashlib
import json
import time
from pathlib import Path

from .fsutil import write_text

from .binary_analysis import (DrawEvent, ROWS, _RestorationContext, _row_history_window,
                               events_from_history, installation_for, predict,
                               restore_missing_events, validate_value)
from .history import dec


SOURCE_BY_ROW = {
    "ФП": "final", "ЛМА": "analysis_best", "КМ": "analysis_consensus",
    "ПиХ": "chaos", "РБ": "godmode", "ЗС": "golden", "НВ": "least",
    "ФП2": "final_v2", "КМ2": "consensus_v2", "РБ2": "godmode_v2", "НВ2": "least_v2",
}
HYPOTHESIS_KEYS = ("5", "7", "10", "12", "14")
CALIBRATION_CONTEXT_TRANSITIONS = 1000
CALIBRATION_CHECKPOINT_EVERY = 25


def _valid_row_transition(left: DrawEvent, right: DrawEvent, row: str) -> bool:
    return (validate_value(left.rows.get(row)) is not None
            and validate_value(right.rows.get(row)) is not None)


def _build_calibration_contexts(
    prior_by_installation: Mapping[str, list[DrawEvent]],
    installations: set[str],
) -> dict[str, dict[str, _RestorationContext]]:
    """Build bounded row contexts with transitions cached for all hypotheses."""
    contexts: dict[str, dict[str, _RestorationContext]] = {}
    for installation in installations:
        prior = prior_by_installation.get(installation, [])
        row_contexts = {}
        for row in ROWS:
            row_events = _row_history_window(prior, row, installation)
            row_contexts[row] = _RestorationContext(row_events, row, installation)
        contexts[installation] = row_contexts
    return contexts


def _append_calibration_context_event(
    contexts: dict[str, dict[str, _RestorationContext]],
    transition_counts: dict[str, dict[str, int]],
    event: DrawEvent,
) -> None:
    """Advance rolling contexts without rescanning the complete installation history."""
    installation = event.installation
    row_contexts = contexts.setdefault(
        installation,
        {row: _RestorationContext((), row, installation) for row in ROWS},
    )
    counts = transition_counts.setdefault(installation, {row: 0 for row in ROWS})
    for row in ROWS:
        window = row_contexts[row]
        window.append(event)
        counts[row] = window.transition_count
        while counts[row] > CALIBRATION_CONTEXT_TRANSITIONS:
            window.popleft()
            counts[row] = window.transition_count
        # Match _row_history_window exactly: retain the left endpoint of the
        # oldest transition in the bounded window, discarding earlier gaps.
        while (counts[row] == CALIBRATION_CONTEXT_TRANSITIONS and len(window) >= 2
               and not _valid_row_transition(window[0], window[1], row)):
            window.popleft()
            counts[row] = window.transition_count


def _event_to_dict(event: DrawEvent) -> dict:
    return {"draw_no": event.draw_no, "installation": event.installation,
            "rows": dict(event.rows), "restored_rows": list(event.restored_rows)}


def _event_from_dict(value: Mapping) -> DrawEvent:
    return DrawEvent(int(value["draw_no"]), str(value["installation"]),
                     dict(value.get("rows") or {}),
                     tuple(value.get("restored_rows") or ()))


def _parse_actual(value: str) -> list[list[int]]:
    blocks = dec(value)
    if len(blocks) != 2 or any(len(block) != 4 or len(set(block)) != 4 for block in blocks):
        raise ValueError("Numeric meta-model requires actual results with exactly four numbers in each of two blocks")
    return [sorted(block) for block in blocks]


def _fingerprint_seed(history: Mapping) -> str:
    payload = {
        "version": history.get("version"),
        "blocks": history.get("blocks"),
        "sources": sorted((history.get("sources") or {}).keys()),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _advance_fingerprint(digest: str, draw_no: int, actual: object,
                         source_maps: Mapping[str, Mapping[int, object]]) -> str:
    record = {
        "draw_no": int(draw_no),
        "actual": actual,
        "sources": {source: values.get(int(draw_no)) for source, values in sorted(source_maps.items())},
    }
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(bytes.fromhex(digest) + encoded.encode("utf-8")).hexdigest()


def _history_prefix_fingerprint(history: Mapping, through_no: int) -> str:
    """Hash the processed prefix in one pass; appended draws do not invalidate it."""
    draw_data = history.get("draws") or {}
    draw_nos = list(map(int, draw_data.get("nos") or []))
    actuals = dict(zip(draw_nos, draw_data.get("actual") or []))
    source_maps = {
        source: {int(no): value for no, value in zip(item.get("nos") or [], item.get("numbers") or [])}
        for source, item in (history.get("sources") or {}).items()
    }
    digest = _fingerprint_seed(history)
    for draw_no in sorted(no for no in draw_nos if no <= through_no):
        digest = _advance_fingerprint(digest, draw_no, actuals.get(draw_no), source_maps)
    return digest


def replay_numeric_draws(history: Mapping, *, start_no: int | None = None,
                         progress=None, checkpoint_path: str | Path | None = None,
                         checkpoint_every: int = 25) -> list[dict]:
    """Causal replay with crash-safe resume and bounded per-target context.

    The hypothesis engines use at most 1,000 adjacent transitions. Supplying the
    last 1,001 events of the active installation preserves those windows while
    avoiding a full-history scan for every target draw.
    """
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
    eligible = [no for no in sorted(draw_nos) if (start_no is None or no >= start_no)]

    output: list[dict] = []
    calibration: list[dict] = []
    cursor = 0
    checkpoint = Path(checkpoint_path) if checkpoint_path else None
    chunk_dir = checkpoint.parent / (checkpoint.stem + "_chunks") if checkpoint else None
    chunk_names: list[str] = []
    chunked_count = 0
    fingerprint = _fingerprint_seed(history)
    if checkpoint and checkpoint.exists():
        try:
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            last_no = int(saved.get("last_draw_no") or 0)
            prefix_ok = (saved.get("version") == 1 and last_no > 0
                         and saved.get("start_no") == start_no
                         and saved.get("prefix_fingerprint") ==
                         _history_prefix_fingerprint(history, last_no))
            if prefix_ok:
                cursor = sum(no <= last_no for no in eligible)
                chunk_names = list(saved.get("chunks") or [])
                for chunk_name in chunk_names:
                    chunk_path = chunk_dir / chunk_name
                    output.extend(json.loads(chunk_path.read_text(encoding="utf-8")))
                chunked_count = len(output)
                # Backward-compatible read for an early single-file checkpoint.
                if not chunk_names and saved.get("replay"):
                    output = list(saved.get("replay") or [])
                    # Re-write legacy snapshot as a chunk at the next checkpoint.
                    chunked_count = 0
                calibration = list(saved.get("calibration") or [])
                fingerprint = saved["prefix_fingerprint"]
        except (OSError, ValueError, TypeError):
            cursor, output, calibration = 0, [], []
            chunk_names, chunked_count = [], 0
            fingerprint = _fingerprint_seed(history)
    if cursor == 0 and eligible:
        fingerprint = _history_prefix_fingerprint(history, eligible[0] - 1)

    if cursor >= len(eligible):
        if progress:
            progress(cursor, len(eligible))
        return output

    # Avoid rebuilding restored binary events when the saved replay already covers
    # the complete current history (the common daily "nothing changed" case).
    # Persist the restored binary event stream separately from numeric replay
    # chunks. A valid prefix cache lets later incremental runs restore only new
    # events; without it restore_missing_events would repeat the expensive full
    # historical synthesis even though the numeric checkpoint had resumed.
    events: list[DrawEvent] | None = None
    event_cache = (checkpoint.parent / (checkpoint.stem + "_events.json")) if checkpoint else None
    if event_cache and event_cache.exists():
        try:
            cached = json.loads(event_cache.read_text(encoding="utf-8"))
            cached_last = int(cached.get("last_draw_no") or 0)
            latest_history_no = max(draw_nos, default=0)
            if (cached.get("version") == 1 and cached_last > 0
                    and cached_last <= latest_history_no
                    and cached.get("prefix_fingerprint") ==
                    _history_prefix_fingerprint(history, cached_last)):
                events = [_event_from_dict(item) for item in cached.get("events") or []]
                raw_new = events_from_history(history, start_no=cached_last + 1)
                if raw_new:
                    events.extend(restore_missing_events(raw_new, prior_events=events))
        except (OSError, ValueError, TypeError, KeyError):
            events = None
    if events is None:
        events = restore_missing_events(events_from_history(history))
    if event_cache:
        latest_event_no = max((event.draw_no for event in events), default=0)
        if latest_event_no:
            write_text(event_cache, json.dumps({
                "version": 1, "last_draw_no": latest_event_no,
                "prefix_fingerprint": _history_prefix_fingerprint(history, latest_event_no),
                "events": [_event_to_dict(event) for event in events],
            }, ensure_ascii=False, separators=(",", ":")))
    event_by_no = {event.draw_no: event for event in events}
    event_cursor = sum(event.draw_no < eligible[cursor] for event in events)
    prior_by_installation: dict[str, list] = {}
    for event in events[:event_cursor]:
        prior_by_installation.setdefault(event.installation, []).append(event)
    if progress:
        progress(cursor, len(eligible))

    def save_checkpoint(processed: int) -> None:
        if not checkpoint or processed <= 0 or processed > len(eligible):
            return
        last_no = eligible[processed - 1]
        nonlocal chunked_count, chunk_names
        if chunk_dir is not None:
            chunk_dir.mkdir(parents=True, exist_ok=True)
            pending = output[chunked_count:]
            if pending:
                chunk_name = f"chunk-{processed:08d}-{last_no}.json"
                write_text(chunk_dir / chunk_name,
                           json.dumps(pending, ensure_ascii=False, separators=(",", ":")))
                chunk_names.append(chunk_name)
                chunked_count = len(output)
        payload = {
            "version": 1,
            "start_no": start_no,
            "last_draw_no": last_no,
            "prefix_fingerprint": fingerprint,
            "chunks": chunk_names,
            "calibration": calibration,
            "updated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        }
        write_text(checkpoint, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

    for index in range(cursor, len(eligible)):
        draw_no = eligible[index]
        fingerprint = _advance_fingerprint(fingerprint, draw_no, actuals.get(draw_no), source_maps)
        try:
            actual = _parse_actual(actuals[draw_no])
        except (KeyError, TypeError, ValueError):
            if checkpoint_every > 0 and (index + 1) % checkpoint_every == 0:
                save_checkpoint(index + 1)
            continue
        installation = installation_for(draw_no)
        while event_cursor < len(events) and events[event_cursor].draw_no < draw_no:
            event = events[event_cursor]
            prior_by_installation.setdefault(event.installation, []).append(event)
            event_cursor += 1

        # Build exact per-row contexts: 1,000 valid adjacent transitions may
        # span more than 1,001 events when a source has missing predictions.
        row_histories = {
            row: _row_history_window(prior_by_installation.get(installation, []), row, installation)
            for row in ROWS
        }
        result = predict([], draw_no, installation, calibration, row_histories=row_histories)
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
        output.append({
            "draw_no": draw_no, "installation": installation,
            "predictions": predictions, "actual": actual, "domain": domains,
        })

        # The target's observed masks enter calibration only after its prediction.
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
            # H14 only consumes the latest 50 records for each row/setup.
            streams: dict[tuple[str, str], list[dict]] = {}
            for record in calibration:
                key = (str(record.get("installation")), str(record.get("row")))
                streams.setdefault(key, []).append(record)
            calibration = [record for stream in streams.values() for record in stream[-50:]]
        if checkpoint_every > 0 and ((index + 1) % checkpoint_every == 0 or index == len(eligible) - 1):
            save_checkpoint(index + 1)
        if progress and (index == len(eligible) - 1 or (index + 1) % 25 == 0
                         or (checkpoint_every > 0 and (index + 1) % checkpoint_every == 0)):
            progress(index + 1, len(eligible))
    return output



def prediction_events_before(history: Mapping, target_draw: int, *,
                             checkpoint_path: str | Path | None = None) -> list[DrawEvent]:
    """Load raw prediction events from a verified cache, converting only appended draws.

    This cache intentionally remains separate from the restored training-event cache:
    live prediction must preserve the same raw observations it used before caching.
    """
    prior_nos = [int(no) for no in (history.get("draws", {}).get("nos") or [])
                 if int(no) < int(target_draw)]
    if not prior_nos:
        return []
    latest_prior_no = max(prior_nos)
    checkpoint = Path(checkpoint_path) if checkpoint_path else None
    cache_path = (checkpoint.with_name(checkpoint.stem + "_prediction_events.json")
                  if checkpoint else None)
    events: list[DrawEvent] | None = None
    cached_last = 0

    if cache_path and cache_path.exists():
        try:
            saved = json.loads(cache_path.read_text(encoding="utf-8"))
            cached_last = int(saved.get("last_draw_no") or 0)
            if (saved.get("version") == 1 and 0 < cached_last <= latest_prior_no
                    and saved.get("prefix_fingerprint") ==
                    _history_prefix_fingerprint(history, cached_last)):
                events = [_event_from_dict(item) for item in saved.get("events") or []]
                if cached_last < latest_prior_no:
                    events.extend(events_from_history(history, start_no=cached_last + 1))
        except (OSError, ValueError, TypeError, KeyError):
            events = None

    # Numeric training already materializes the complete restored event cache.
    # Reuse it as the source for raw prediction events, undoing only rows that
    # were synthesized during restoration. This avoids another full-history
    # encode_hit_mask pass on the first prediction after training.
    training_cache = (checkpoint.with_name(checkpoint.stem + "_events.json")
                      if checkpoint else None)
    if events is None and training_cache and training_cache.exists():
        try:
            saved = json.loads(training_cache.read_text(encoding="utf-8"))
            cached_last = int(saved.get("last_draw_no") or 0)
            if (saved.get("version") == 1 and 0 < cached_last <= latest_prior_no
                    and saved.get("prefix_fingerprint") ==
                    _history_prefix_fingerprint(history, cached_last)):
                events = []
                for item in saved.get("events") or []:
                    event = _event_from_dict(item)
                    rows = dict(event.rows)
                    for row in event.restored_rows:
                        rows[row] = None
                    events.append(DrawEvent(event.draw_no, event.installation, rows))
                if cached_last < latest_prior_no:
                    events.extend(events_from_history(history, start_no=cached_last + 1))
        except (OSError, ValueError, TypeError, KeyError):
            events = None

    if events is None:
        events = events_from_history(history)

    events = sorted((event for event in events if event.draw_no < target_draw),
                    key=lambda event: event.draw_no)
    if cache_path:
        write_text(cache_path, json.dumps({
            "version": 1,
            "last_draw_no": latest_prior_no,
            "prefix_fingerprint": _history_prefix_fingerprint(history, latest_prior_no),
            "events": [_event_to_dict(event) for event in events],
        }, ensure_ascii=False, separators=(",", ":")))
    return events



def _reconcile_event_cache(cached_items: list[Mapping], history: Mapping,
                           cached_last: int, latest_history_no: int,
                           progress=None) -> tuple[list[DrawEvent], int | None, int]:
    """Reuse an unchanged cached prefix and rebuild only the changed suffix."""
    cached_events = sorted((_event_from_dict(item) for item in cached_items),
                           key=lambda event: event.draw_no)
    raw_events = events_from_history(history)
    raw_by_no = {event.draw_no: event for event in raw_events}
    cached_by_no = {event.draw_no: event for event in cached_events}
    through = min(int(cached_last), int(latest_history_no))
    differing = set(no for no in raw_by_no if no <= through) ^ set(
        no for no in cached_by_no if no <= through
    )
    first_changed = min(differing) if differing else None
    if first_changed is None:
        for draw_no in sorted(no for no in raw_by_no if no <= through):
            cached = cached_by_no[draw_no]
            raw = raw_by_no[draw_no]
            if cached.installation != raw.installation:
                first_changed = draw_no
                break
            restored = set(cached.restored_rows)
            for row in ROWS:
                current_value = raw.rows.get(row)
                if row in restored:
                    if current_value is not None:
                        first_changed = draw_no
                        break
                elif cached.rows.get(row) != current_value:
                    first_changed = draw_no
                    break
            if first_changed is not None:
                break
    if first_changed is None:
        prefix = cached_events
        suffix_start = int(cached_last) + 1
    else:
        prefix = [event for event in cached_events if event.draw_no < first_changed]
        suffix_start = first_changed
    raw_suffix = [event for event in raw_events if event.draw_no >= suffix_start]
    if raw_suffix:
        rebuilt = restore_missing_events(raw_suffix, prior_events=prefix, progress=progress)
    else:
        rebuilt = []
    result = prefix + rebuilt
    result.sort(key=lambda event: event.draw_no)
    return result, first_changed, len(prefix)

def calibration_before(history: Mapping, target_draw: int, *,
                       checkpoint_path: str | Path | None = None,
                       progress=None, diagnostics=None) -> list[dict]:
    """Return causal H14 calibration, extending verified checkpoints incrementally.

    The numeric replay checkpoint also tracks completed numeric replay chunks, so
    prediction must never advance its last_draw_no independently. Incremental
    prediction calibration is therefore persisted in a separate sidecar file.
    """
    checkpoint = Path(checkpoint_path) if checkpoint_path else None
    draw_data = history.get("draws") or {}
    history_draw_values = [int(no) for no in (draw_data.get("nos") or [])]
    history_draw_nos = sorted(history_draw_values)
    draw_nos = [no for no in history_draw_nos if no < int(target_draw)]
    if not draw_nos:
        return []
    latest_prior_no = max(draw_nos)
    actuals = dict(zip(history_draw_values, draw_data.get("actual") or []))
    source_maps = {
        source: {int(no): value for no, value in zip(
            item.get("nos") or [], item.get("numbers") or []
        )}
        for source, item in (history.get("sources") or {}).items()
    }

    def report_phase(name: str, status: str, started: float, **details) -> None:
        if diagnostics:
            diagnostics(name, status, round(time.perf_counter() - started, 3),
                        details or None)

    phase_started = time.perf_counter()
    report_phase("load_calibration_cache", "running", phase_started)
    saved_candidates: list[tuple[int, list[dict], str]] = []
    stale_saved_candidates: list[tuple[int, list[dict], str]] = []
    if checkpoint:
        # Prefer the calibration sidecar when it is newer than the numeric replay
        # checkpoint. The latter must remain untouched until replay chunks catch up.
        for candidate in (checkpoint.with_name(checkpoint.stem + "_calibration.json"),
                          checkpoint):
            try:
                saved = json.loads(candidate.read_text(encoding="utf-8"))
                last_no = int(saved.get("last_draw_no") or 0)
                if saved.get("version") == 1 and 0 < last_no <= latest_prior_no:
                    candidate = (
                        last_no, list(saved.get("calibration") or []),
                        saved.get("prefix_fingerprint"),
                    )
                    stale_saved_candidates.append(candidate)
                    if saved.get("prefix_fingerprint") == _history_prefix_fingerprint(history, last_no):
                        saved_candidates.append(candidate)
            except (OSError, ValueError, TypeError):
                continue
    report_phase("load_calibration_cache", "completed", phase_started,
                 valid_candidates=len(saved_candidates))

    if saved_candidates:
        last_no, calibration, _ = max(saved_candidates, key=lambda item: item[0])
    else:
        last_no, calibration = 0, []

    if last_no >= latest_prior_no:
        return calibration

    event_cache_phase_started = time.perf_counter()
    report_phase("load_event_cache", "running", event_cache_phase_started)
    # Reuse the restored event cache and restore only the suffix when possible.
    # Record the expensive sub-operations separately: a timeout must identify
    # whether cache parsing, fingerprint validation, suffix restoration, or a
    # full cache rebuild is responsible.
    events: list[DrawEvent] | None = None
    used_event_cache = False
    event_cache = (checkpoint.with_name(checkpoint.stem + "_events.json")
                   if checkpoint else None)
    cache_rejection_reason = "cache_file_missing"
    reconciled_first_changed = None
    reused_prefix_events = 0
    if event_cache and event_cache.exists():
        phase_started = time.perf_counter()
        try:
            cache_bytes = event_cache.stat().st_size
            report_phase("read_event_cache", "running", phase_started,
                         cache_bytes=cache_bytes)
            cached = json.loads(event_cache.read_text(encoding="utf-8"))
            cached_items = cached.get("events") or []
            report_phase("read_event_cache", "completed", phase_started,
                         cached_events=len(cached_items), cache_bytes=cache_bytes)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            cache_rejection_reason = f"cache_read_error:{type(exc).__name__}"
            report_phase("read_event_cache", "failed", phase_started,
                         error=f"{type(exc).__name__}: {exc}")
            cached = None

        if cached is not None:
            try:
                cached_last = int(cached.get("last_draw_no") or 0)
            except (TypeError, ValueError):
                cached_last = 0
            latest_history_no = max(draw_nos, default=0)
            phase_started = time.perf_counter()
            report_phase("validate_event_cache_fingerprint", "running", phase_started,
                         cached_last_draw=cached_last, latest_history_draw=latest_history_no)
            if cached.get("version") != 1:
                fingerprint_reason = "unsupported_cache_version"
            elif cached_last <= 0:
                fingerprint_reason = "missing_cached_last_draw"
            elif cached_last > latest_history_no:
                fingerprint_reason = "cache_ahead_of_history"
            else:
                current_fingerprint = _history_prefix_fingerprint(history, cached_last)
                fingerprint_reason = (
                    "valid" if cached.get("prefix_fingerprint") == current_fingerprint
                    else "prefix_fingerprint_mismatch"
                )
            fingerprint_valid = fingerprint_reason == "valid"
            report_phase("validate_event_cache_fingerprint", "completed", phase_started,
                         fingerprint_valid=fingerprint_valid,
                         rejection_reason=fingerprint_reason,
                         cached_last_draw=cached_last,
                         latest_history_draw=latest_history_no)
            if fingerprint_reason in {"valid", "prefix_fingerprint_mismatch"}:
                try:
                    phase_started = time.perf_counter()
                    report_phase("restore_event_cache_suffix", "running", phase_started,
                                 cached_events=len(cached_items),
                                 suffix_start=cached_last + 1,
                                 reconciliation=not fingerprint_valid)
                    def report_restore(done, total, draw_no):
                        report_phase(
                            "restore_event_cache_suffix", "running", phase_started,
                            suffix_events=total, processed_suffix_events=done,
                            last_processed_draw=draw_no,
                        )
                    if fingerprint_valid:
                        # A verified prefix needs no row-by-row reconciliation.
                        # Convert only newly appended draws; scanning the entire
                        # history here would defeat the incremental cache.
                        events = sorted(
                            (_event_from_dict(item) for item in cached_items),
                            key=lambda event: event.draw_no,
                        )
                        reused_prefix_events = len(events)
                        raw_suffix = events_from_history(
                            history, start_no=cached_last + 1
                        )
                        if raw_suffix:
                            events.extend(restore_missing_events(
                                raw_suffix, prior_events=events,
                                progress=report_restore,
                            ))
                    else:
                        # A mismatched fingerprint may reflect corrected historical
                        # observations, so compare raw events before trusting a prefix.
                        events, reconciled_first_changed, reused_prefix_events = (
                            _reconcile_event_cache(
                                cached_items, history, cached_last, latest_history_no,
                                progress=report_restore,
                            )
                        )
                    used_event_cache = True
                    cache_rejection_reason = (
                        "valid" if fingerprint_valid else "prefix_fingerprint_mismatch_reconciled"
                    )
                    report_phase("restore_event_cache_suffix", "completed", phase_started,
                                 cached_events=len(cached_items),
                                 suffix_events=max(0, len(events) - reused_prefix_events),
                                 first_changed_draw=reconciled_first_changed,
                                 reused_prefix_events=reused_prefix_events,
                                 cache_reconciled=not fingerprint_valid)
                except (ValueError, TypeError, KeyError) as exc:
                    cache_rejection_reason = f"cache_reconcile_error:{type(exc).__name__}"
                    events = None
            else:
                cache_rejection_reason = str(fingerprint_reason)
    if events is None:
        phase_started = time.perf_counter()
        report_phase("rebuild_event_cache_full", "running", phase_started,
                     history_draws=len(draw_nos), cache_reused=False,
                     cache_rejection_reason=cache_rejection_reason)
        raw_events = events_from_history(history)
        def report_full_restore(done, total, draw_no):
            report_phase(
                "rebuild_event_cache_full", "running", phase_started,
                history_events=total, processed_events=done,
                last_processed_draw=draw_no,
            )
        events = restore_missing_events(raw_events, progress=report_full_restore)
        report_phase("rebuild_event_cache_full", "completed", phase_started,
                     event_count=len(events), cache_reused=False)
    # If the whole-prefix fingerprint changed, the event-level reconciliation
    # tells us whether the old calibration checkpoint is still causally usable.
    # Reuse it unchanged when no raw event changed. If a change occurred, retain
    # only the pre-change calibration window, and only when every retained
    # installation/row stream still has its complete 50-record context.
    if not saved_candidates and stale_saved_candidates and used_event_cache:
        if reconciled_first_changed is None:
            saved_candidates.extend(stale_saved_candidates)
        else:
            for candidate_last, candidate_calibration, candidate_fingerprint in sorted(
                stale_saved_candidates, key=lambda item: item[0], reverse=True
            ):
                if candidate_last < reconciled_first_changed:
                    continue
                prior_calibration = [
                    record for record in candidate_calibration
                    if int(record.get("draw_no", 0)) < reconciled_first_changed
                ]
                streams: dict[tuple[str, str], int] = {}
                for record in prior_calibration:
                    key = (str(record.get("installation")), str(record.get("row")))
                    streams[key] = streams.get(key, 0) + 1
                raw_streams: set[tuple[str, str]] = set()
                for event in events:
                    if event.draw_no >= reconciled_first_changed:
                        continue
                    restored_rows = set(event.restored_rows)
                    for row in ROWS:
                        if event.rows.get(row) is not None and row not in restored_rows:
                            raw_streams.add((str(event.installation), str(row)))
                # A calibration stream is capped at 50 records. Reusing a
                # truncated stream is safe only when all raw streams already
                # have their complete pre-change 50-record window.
                if (raw_streams and all(streams.get(key, 0) == 50
                                        for key in raw_streams)):
                    saved_candidates.append((
                        reconciled_first_changed - 1, prior_calibration,
                        candidate_fingerprint,
                    ))
                    break

    if not saved_candidates and stale_saved_candidates and used_event_cache:
        report_phase("reconcile_calibration_cache", "completed", time.perf_counter(),
                     reused=False, first_changed_draw=reconciled_first_changed,
                     reason="insufficient_pre_change_calibration_window")
    elif saved_candidates and stale_saved_candidates:
        report_phase("reconcile_calibration_cache", "completed", time.perf_counter(),
                     reused=True, first_changed_draw=reconciled_first_changed,
                     calibration_records=len(saved_candidates[-1][1]))

    if saved_candidates:
        last_no, calibration, _ = max(saved_candidates, key=lambda item: item[0])

    # Start from one verified prefix digest, then advance it only across newly
    # processed draws. Re-hashing the complete history at every checkpoint made
    # checkpoint cost grow quadratically with archive length.
    fingerprint = _history_prefix_fingerprint(history, last_no) if checkpoint else ""
    fingerprint_draw_cursor = sum(no <= last_no for no in history_draw_nos)

    def fingerprint_through(through_no: int) -> str:
        nonlocal fingerprint, fingerprint_draw_cursor
        while (fingerprint_draw_cursor < len(history_draw_nos)
               and history_draw_nos[fingerprint_draw_cursor] <= int(through_no)):
            draw_no = history_draw_nos[fingerprint_draw_cursor]
            fingerprint = _advance_fingerprint(
                fingerprint, draw_no, actuals.get(draw_no), source_maps
            )
            fingerprint_draw_cursor += 1
        return fingerprint

    report_phase("load_event_cache", "completed", event_cache_phase_started,
                 cache_reused=used_event_cache, event_count=len(events))
    events.sort(key=lambda event: event.draw_no)
    if event_cache:
        latest_event_no = max((event.draw_no for event in events), default=0)
        if latest_event_no:
            write_text(event_cache, json.dumps({
                "version": 1,
                "last_draw_no": latest_event_no,
                "prefix_fingerprint": _history_prefix_fingerprint(history, latest_event_no),
                "events": [_event_to_dict(event) for event in events],
            }, ensure_ascii=False, separators=(",", ":")))
    phase_started = time.perf_counter()
    report_phase("prepare_calibration_contexts", "running", phase_started)
    prior_by_installation: dict[str, list[DrawEvent]] = {}
    for event in events:
        if event.draw_no <= last_no:
            prior_by_installation.setdefault(event.installation, []).append(event)

    pending_events = [event for event in events
                      if last_no < event.draw_no < target_draw]

    # Calibration retains only the latest 50 raw observations per row and
    # installation. Recomputing model predictions for older pending events
    # cannot affect the returned calibration once that stream is full.
    pending_by_stream: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for event in pending_events:
        restored_rows = set(event.restored_rows)
        for row in ROWS:
            if (row in restored_rows
                    or validate_value(event.rows.get(row)) is None):
                continue
            key = (event.installation, row)
            pending_by_stream.setdefault(key, []).append((event.draw_no, row))
    selected_rows_by_draw: dict[int, set[str]] = {}
    for _key, candidates in pending_by_stream.items():
        # Newer observations supersede older cached records. Only the latest
        # 50 pending observations per stream can survive the rolling cap.
        for draw_no, row in candidates[-50:]:
            selected_rows_by_draw.setdefault(draw_no, set()).add(row)

    active_installations = {event.installation for event in pending_events}
    row_contexts_by_installation = _build_calibration_contexts(
        prior_by_installation, active_installations
    )
    transition_counts = {
        installation: {
            row: window.transition_count
            for row, window in row_contexts.items()
        }
        for installation, row_contexts in row_contexts_by_installation.items()
    }
    report_phase("prepare_calibration_contexts", "completed", phase_started,
                 pending_events=len(pending_events),
                 installations=sorted(active_installations))
    process_started = time.perf_counter()
    report_phase("process_calibration_events", "running", process_started,
                 pending_events=len(pending_events))

    def persist_calibration_checkpoint(through_no: int, processed_events: int) -> None:
        if not checkpoint:
            return
        save_started = time.perf_counter()
        report_phase("save_calibration_cache", "running", save_started,
                     checkpoint_draw=through_no, processed_events=processed_events)
        fingerprint_started = time.perf_counter()
        prefix_fingerprint = fingerprint_through(through_no)
        fingerprint_elapsed = round(time.perf_counter() - fingerprint_started, 3)
        write_started = time.perf_counter()
        write_text(
            checkpoint.with_name(checkpoint.stem + "_calibration.json"),
            json.dumps({
                "version": 1,
                "last_draw_no": int(through_no),
                "prefix_fingerprint": prefix_fingerprint,
                "calibration": calibration,
                "updated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
            }, ensure_ascii=False, separators=(",", ":")),
        )
        write_elapsed = round(time.perf_counter() - write_started, 3)
        report_phase("save_calibration_cache", "completed", save_started,
                     checkpoint_draw=through_no, processed_events=processed_events,
                     calibration_records=len(calibration),
                     fingerprint_elapsed_seconds=fingerprint_elapsed,
                     file_write_elapsed_seconds=write_elapsed)

    calibration_peer_activity_cache: dict[int, tuple[int, tuple[int, ...]]] = {}
    prediction_elapsed = 0.0
    prediction_calls = 0
    for event_index, event in enumerate(pending_events, start=1):
        if event.draw_no <= last_no or event.draw_no >= target_draw:
            continue
        if progress and (event_index == 1 or event_index % 25 == 0):
            progress(event_index - 1, len(pending_events), event.draw_no)
        rows_to_calibrate = selected_rows_by_draw.get(event.draw_no, set())
        if rows_to_calibrate:
            row_histories = row_contexts_by_installation.get(
                event.installation,
                {row: _RestorationContext((), row, event.installation) for row in ROWS},
            )
            selected_rows = tuple(row for row in ROWS if row in rows_to_calibrate)
            predict_started = time.perf_counter()
            result = predict(
                [], event.draw_no, event.installation, calibration,
                row_names=selected_rows, row_histories=row_histories,
                peer_activity_cache=calibration_peer_activity_cache,
                raw_only=True,
            )
            prediction_elapsed += time.perf_counter() - predict_started
            prediction_calls += 1
            # Match replay_numeric_draws: restored masks are not ground-truth
            # calibration labels and must not enter the calibration stream.
            for row in selected_rows:
                observed = event.rows.get(row)
                raw = result.raw_predictions.get(row, {})
                if (observed is None
                        or any(key not in raw for key in ("10", "12", "7", "5"))):
                    continue
                calibration.append({
                    "draw_no": event.draw_no, "row": row, "installation": event.installation,
                    "actual": observed,
                    "probabilities": {
                        key: list(raw[key].bit_probabilities) for key in ("10", "12", "7", "5")
                    },
                })
            streams: dict[tuple[str, str], list[dict]] = {}
            for record in calibration:
                key = (str(record.get("installation")), str(record.get("row")))
                streams.setdefault(key, []).append(record)
            calibration = [record for stream in streams.values() for record in stream[-50:]]
        _append_calibration_context_event(
            row_contexts_by_installation, transition_counts, event
        )
        if checkpoint and (
            event_index % CALIBRATION_CHECKPOINT_EVERY == 0
            or event_index == len(pending_events)
        ):
            # The sidecar advances independently from numeric replay chunks.
            # A restart resumes strictly after this causally verified draw.
            persist_calibration_checkpoint(event.draw_no, event_index)
        if progress and (event_index == len(pending_events) or event_index % 25 == 0):
            progress(event_index, len(pending_events), event.draw_no)
        if (event_index == len(pending_events) or event_index % 25 == 0):
            report_phase(
                "process_calibration_events", "running", process_started,
                pending_events=len(pending_events), processed_events=event_index,
                prediction_calls=prediction_calls,
                prediction_elapsed_seconds=round(prediction_elapsed, 3),
            )

    report_phase("process_calibration_events", "completed", process_started,
                 processed_events=len(pending_events),
                 prediction_calls=prediction_calls,
                 prediction_elapsed_seconds=round(prediction_elapsed, 3))
    return calibration
