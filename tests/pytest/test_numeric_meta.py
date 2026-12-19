from __future__ import annotations

import pytest

from lottery.numeric_meta import (
    HYPOTHESES, candidate_features, make_examples, predict_next, train_walk_forward,
)


def _draw(draw_no: int, installation: str = "U1") -> dict:
    predictions = {
        key: [
            sorted({1 + (draw_no + index + j) % 8 for j in range(4)}),
            sorted({11 + (draw_no + index + j) % 8 for j in range(4)}),
        ]
        for index, key in enumerate(HYPOTHESES)
    }
    return {
        "draw_no": draw_no, "installation": installation,
        "predictions": predictions,
        "actual": [[1, 3, 5, 7], [11, 13, 15, 17]],
        "domain": [list(range(1, 9)), list(range(11, 19))],
    }


def test_features_keep_blocks_separate_and_have_fixed_shape():
    draw = _draw(1)
    features = candidate_features(3, 0, draw["predictions"], [])
    assert len(features) == 8
    assert features[:5] == [float(3 in draw["predictions"][key][0]) for key in HYPOTHESES]
    assert candidate_features(13, 1, draw["predictions"], [])[:5] == [
        float(13 in draw["predictions"][key][1]) for key in HYPOTHESES
    ]


def test_training_requires_full_candidate_domains():
    draw = _draw(1)
    del draw["domain"]
    with pytest.raises(ValueError, match="full candidate domain"):
        make_examples([draw])


def test_prior_actuals_are_isolated_by_installation():
    draws = [_draw(1, "U1"), _draw(2, "U2"), _draw(3, "U1")]
    examples = make_examples(draws)
    # First U1 and first U2 observations have no prior history from another setup.
    u1_first = next(x for x in examples["U1"]["0"] if x["draw_no"] == 1 and x["number"] == 1)
    u2_first = next(x for x in examples["U2"]["0"] if x["draw_no"] == 2 and x["number"] == 1)
    assert u1_first["features"][-2:] == [0.0, 0.0]
    assert u2_first["features"][-2:] == [0.0, 0.0]


def test_walk_forward_is_expanding_and_models_are_per_installation_and_block():
    draws = [_draw(number, "U1" if number % 2 else "U2") for number in range(1, 81)]
    model = train_walk_forward(draws, min_train_draws=10, refit_every=5)
    assert model["first_no"] == 1
    assert model["last_no"] == 80
    assert set(model["models"]) == {"U1", "U2"}
    for installation in ("U1", "U2"):
        assert set(model["models"][installation]) == {"0", "1"}
        for block in ("0", "1"):
            diag = model["diagnostics"][installation][block]
            assert diag["walk_forward_draws"] > 0
            assert diag["walk_forward_brier"] is not None
            assert diag["min_train_draws"] == 10


def test_prediction_returns_four_numbers_per_independent_block():
    draws = [_draw(number, "U1") for number in range(1, 61)]
    model = train_walk_forward(draws, min_train_draws=10)
    result = predict_next(
        model, _draw(61)["predictions"],
        [[[1, 3, 5, 7], [11, 13, 15, 17]]],
        [list(range(1, 9)), list(range(11, 19))], "U1",
    )
    assert len(result["blocks"]) == 2
    assert all(len(block) == 4 and len(set(block)) == 4 for block in result["blocks"])
    assert set(result["blocks"][0]).isdisjoint(set(range(11, 19)))
    assert set(result["blocks"][1]).isdisjoint(set(range(1, 9)))


def test_wrong_installation_does_not_borrow_another_installation_model():
    draws = [_draw(number, "U1") for number in range(1, 61)]
    model = train_walk_forward(draws, min_train_draws=10)
    result = predict_next(model, _draw(61, "U2")["predictions"], [],
                          [list(range(1, 9)), list(range(11, 19))], "U2")
    assert result["installation"] == "U2"
    assert all(len(block) == 4 for block in result["blocks"])


def test_invalid_hypothesis_block_shape_is_rejected():
    draw = _draw(1)
    draw["predictions"]["5"][1] = [11, 12, 12]
    with pytest.raises(ValueError, match="duplicate numbers"):
        make_examples([draw])


def test_historical_replay_builds_five_numeric_hypotheses_from_prior_masks():
    from lottery.numeric_replay import replay_numeric_draws

    draw_nos = list(range(14689, 14697))
    actual = ["1,2,3,4|21,22,23,24"] * len(draw_nos)
    sources = {}
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    for source in source_names:
        sources[source] = {
            "nos": draw_nos,
            "numbers": ["1,2,3,4|21,22,23,24"] * len(draw_nos),
        }
    history = {
        "version": 1,
        "draws": {"nos": draw_nos, "actual": actual},
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": sources,
    }
    replay = replay_numeric_draws(history)
    assert len(replay) == len(draw_nos)
    assert replay[0]["installation"] == "U1"
    assert set(replay[0]["predictions"]) == set(HYPOTHESES)
    assert all(len(replay[0]["predictions"][key]) == 2 for key in HYPOTHESES)
    assert replay[0]["actual"] == [[1, 2, 3, 4], [21, 22, 23, 24]]


def test_engine_cli_source_is_valid_python():
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "python" / "lp.py"
    ast.parse(source.read_text(encoding="utf-8"), filename=str(source))



def test_numeric_replay_resumes_from_atomic_checkpoint(tmp_path):
    from lottery.numeric_replay import replay_numeric_draws

    draw_nos = list(range(14689, 14699))
    actual = ["1,2,3,4|21,22,23,24"] * len(draw_nos)
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    sources = {
        source: {"nos": draw_nos,
                 "numbers": ["1,2,3,4|21,22,23,24"] * len(draw_nos)}
        for source in source_names
    }
    history = {
        "version": 1,
        "draws": {"nos": draw_nos, "actual": actual},
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": sources,
    }
    checkpoint = tmp_path / "numeric-replay.json"

    def interrupt(done, total):
        if done >= 5:
            raise RuntimeError("simulated interruption")

    with pytest.raises(RuntimeError, match="simulated interruption"):
        replay_numeric_draws(history, progress=interrupt, checkpoint_path=checkpoint,
                             checkpoint_every=1)

    resumed_progress = []
    resumed = replay_numeric_draws(
        history, progress=lambda done, total: resumed_progress.append((done, total)),
        checkpoint_path=checkpoint, checkpoint_every=1,
    )
    fresh = replay_numeric_draws(history)
    assert resumed == fresh
    assert resumed_progress[0] == (5, 10)


def test_numeric_replay_uses_actual_first_draw_number_and_caches_restored_events(tmp_path, monkeypatch):
    import lottery.numeric_replay as replay_module
    from lottery.numeric_replay import replay_numeric_draws

    draw_nos = list(range(200, 208))
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    history = {
        "version": 1,
        "draws": {"nos": draw_nos, "actual": ["1,2,3,4|21,22,23,24"] * len(draw_nos)},
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": {
            source: {"nos": draw_nos,
                     "numbers": ["1,2,3,4|21,22,23,24"] * len(draw_nos)}
            for source in source_names
        },
    }
    checkpoint = tmp_path / "numeric-replay.json"
    first = replay_numeric_draws(history, checkpoint_path=checkpoint, checkpoint_every=1)
    assert [item["draw_no"] for item in first] == draw_nos

    extended_nos = draw_nos + [208, 209]
    extended = {
        **history,
        "draws": {"nos": extended_nos,
                  "actual": ["1,2,3,4|21,22,23,24"] * len(extended_nos)},
        "sources": {
            source: {"nos": extended_nos,
                     "numbers": ["1,2,3,4|21,22,23,24"] * len(extended_nos)}
            for source in source_names
        },
    }
    restored_sizes = []
    original_restore = replay_module.restore_missing_events

    def track_restore(events, **kwargs):
        restored_sizes.append(len(events))
        return original_restore(events, **kwargs)

    monkeypatch.setattr(replay_module, "restore_missing_events", track_restore)
    resumed = replay_numeric_draws(extended, checkpoint_path=checkpoint, checkpoint_every=1)
    assert resumed[:len(first)] == first
    assert len(resumed) == 10
    assert restored_sizes == [2]


def test_numeric_replay_checkpoint_accepts_appended_draws(tmp_path):
    from lottery.numeric_replay import replay_numeric_draws

    draw_nos = list(range(14689, 14697))
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    history = {
        "version": 1,
        "draws": {"nos": draw_nos, "actual": ["1,2,3,4|21,22,23,24"] * len(draw_nos)},
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": {
            source: {"nos": draw_nos,
                     "numbers": ["1,2,3,4|21,22,23,24"] * len(draw_nos)}
            for source in source_names
        },
    }
    checkpoint = tmp_path / "numeric-replay.json"
    first = replay_numeric_draws(history, checkpoint_path=checkpoint, checkpoint_every=1)
    extended_nos = draw_nos + [14697, 14698]
    extended = {
        **history,
        "draws": {"nos": extended_nos,
                  "actual": ["1,2,3,4|21,22,23,24"] * len(extended_nos)},
        "sources": {
            source: {"nos": extended_nos,
                     "numbers": ["1,2,3,4|21,22,23,24"] * len(extended_nos)}
            for source in source_names
        },
    }
    progress = []
    appended = replay_numeric_draws(
        extended, checkpoint_path=checkpoint, checkpoint_every=1,
        progress=lambda done, total: progress.append((done, total)),
    )
    assert appended[:len(first)] == first
    assert len(appended) == len(first) + 2
    assert progress[0] == (len(first), len(extended_nos))



def test_incremental_numeric_update_keeps_old_diagnostics_and_adds_only_new_draws():
    from lottery.numeric_meta import update_walk_forward

    initial_draws = [_draw(number, "U1" if number % 2 else "U2") for number in range(1, 61)]
    complete_draws = initial_draws + [
        _draw(number, "U1" if number % 2 else "U2") for number in range(61, 81)
    ]
    model = train_walk_forward(initial_draws, min_train_draws=10, refit_every=5)
    before = model["diagnostics"]["U1"]["0"]["walk_forward_draws"]
    updated = update_walk_forward(model, complete_draws, min_train_draws=10, refit_every=5)

    assert updated["last_no"] == 80
    assert updated["incremental_from"] == 60
    assert updated["incremental_draws"] == 20
    assert updated["diagnostics"]["U1"]["0"]["draws"] == 40
    assert updated["diagnostics"]["U1"]["0"]["walk_forward_draws"] >= before
    assert updated["diagnostics"]["U1"]["0"]["evaluation_mode"] == "causal_incremental"
    assert updated["models"]["U1"]["0"] is not None
    assert updated["models"]["U1"]["1"] is not None



def test_calibration_before_reuses_verified_completed_replay_checkpoint(tmp_path, monkeypatch):
    import json
    import lottery.numeric_replay as replay_module
    from lottery.numeric_replay import calibration_before, _history_prefix_fingerprint

    draw_nos = [14689, 14690, 14691]
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    history = {
        "version": 1,
        "draws": {"nos": draw_nos, "actual": ["1,2,3,4|21,22,23,24"] * 3},
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": {
            source: {"nos": draw_nos,
                     "numbers": ["1,2,3,4|21,22,23,24"] * 3}
            for source in source_names
        },
    }
    cached = [{"draw_no": 14691, "row": "ФП", "installation": "U1",
               "actual": "0000/0000", "probabilities": {}}]
    checkpoint = tmp_path / "numeric_meta_replay_checkpoint.json"
    checkpoint.write_text(json.dumps({
        "version": 1,
        "last_draw_no": 14691,
        "prefix_fingerprint": _history_prefix_fingerprint(history, 14691),
        "calibration": cached,
    }), encoding="utf-8")

    def unexpected_rebuild(*args, **kwargs):
        raise AssertionError("full historical calibration replay should not run")

    monkeypatch.setattr(replay_module, "events_from_history", unexpected_rebuild)
    assert calibration_before(history, 14692, checkpoint_path=checkpoint) == cached

def test_calibration_before_extends_stale_checkpoint_incrementally_and_caches_sidecar(
    tmp_path, monkeypatch
):
    import json
    import lottery.numeric_replay as replay_module
    from lottery.numeric_replay import calibration_before, replay_numeric_draws

    draw_nos = list(range(14689, 14696))
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]

    def make_history(nos):
        return {
            "version": 1,
            "draws": {
                "nos": nos,
                "actual": ["1,2,3,4|21,22,23,24"] * len(nos),
            },
            "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
            "sources": {
                source: {
                    "nos": nos,
                    "numbers": ["1,2,3,4|21,22,23,24"] * len(nos),
                }
                for source in source_names
            },
        }

    checkpoint = tmp_path / "numeric_meta_replay_checkpoint.json"
    initial_history = make_history(draw_nos)
    replay_numeric_draws(
        initial_history, checkpoint_path=checkpoint, checkpoint_every=1
    )

    extended_nos = draw_nos + [14696, 14697, 14698, 14699]
    extended_history = make_history(extended_nos)
    expected = calibration_before(extended_history, 14700)

    restored_sizes = []
    converted_suffixes = []
    original_restore = replay_module.restore_missing_events
    original_events_from_history = replay_module.events_from_history

    def track_restore(events, **kwargs):
        restored_sizes.append(len(events))
        return original_restore(events, **kwargs)

    def track_event_conversion(payload, start_no=None):
        converted_suffixes.append(start_no)
        return original_events_from_history(payload, start_no=start_no)

    monkeypatch.setattr(replay_module, "restore_missing_events", track_restore)
    monkeypatch.setattr(replay_module, "events_from_history", track_event_conversion)
    progress_updates = []
    diagnostic_updates = []
    actual = calibration_before(
        extended_history, 14700, checkpoint_path=checkpoint,
        progress=lambda done, total, last_no: progress_updates.append((done, total, last_no)),
        diagnostics=lambda phase, status, elapsed, details=None:
            diagnostic_updates.append((phase, status, details)),
    )

    assert actual == expected
    assert progress_updates == [(0, 4, 14696), (4, 4, 14699)]
    assert {phase for phase, _status, _details in diagnostic_updates} >= {
        "load_calibration_cache", "load_event_cache", "read_event_cache",
        "validate_event_cache_fingerprint", "restore_event_cache_suffix",
        "prepare_calibration_contexts", "process_calibration_events",
        "save_calibration_cache",
    }
    assert any(details and details.get("processed_suffix_events") == 4
               for phase, status, details in diagnostic_updates
               if phase == "restore_event_cache_suffix" and status == "running")
    assert all(status in {"running", "completed"}
               for _phase, status, _details in diagnostic_updates)
    # The event cache was already valid through 14695: only four new events
    # should be converted and restored, not the complete historical event stream.
    assert converted_suffixes == [14696]
    assert restored_sizes == [4]

    sidecar = checkpoint.with_name(checkpoint.stem + "_calibration.json")
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["last_draw_no"] == 14699
    assert saved["version"] == 1

    def unexpected_rebuild(*args, **kwargs):
        raise AssertionError("up-to-date calibration sidecar should be reused")

    monkeypatch.setattr(replay_module, "events_from_history", unexpected_rebuild)
    monkeypatch.setattr(replay_module, "restore_missing_events", unexpected_rebuild)
    assert calibration_before(
        extended_history, 14700, checkpoint_path=checkpoint
    ) == actual


def test_prediction_events_use_cache_and_restore_only_new_suffix(tmp_path, monkeypatch):
    import lottery.numeric_replay as replay_module
    from lottery.numeric_replay import prediction_events_before

    draw_nos = list(range(200, 208))
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]

    def make_history(nos):
        return {
            "version": 1,
            "draws": {"nos": nos,
                      "actual": ["1,2,3,4|21,22,23,24"] * len(nos)},
            "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
            "sources": {
                source: {"nos": nos,
                         "numbers": ["1,2,3,4|21,22,23,24"] * len(nos)}
                for source in source_names
            },
        }

    checkpoint = tmp_path / "numeric_meta_replay_checkpoint.json"
    history = make_history(draw_nos)
    from lottery.numeric_replay import replay_numeric_draws
    replay_numeric_draws(history, checkpoint_path=checkpoint, checkpoint_every=1)
    original = replay_module.events_from_history

    def unexpected_full_rebuild(*args, **kwargs):
        raise AssertionError("verified raw prediction-event cache should be reused")

    monkeypatch.setattr(replay_module, "events_from_history", unexpected_full_rebuild)
    initial = prediction_events_before(history, 208, checkpoint_path=checkpoint)
    assert [event.draw_no for event in initial] == draw_nos
    cached = prediction_events_before(history, 208, checkpoint_path=checkpoint)
    assert cached == initial

    extended = make_history(draw_nos + [208, 209])
    requested_suffixes = []

    def track_suffix(payload, start_no=None):
        requested_suffixes.append(start_no)
        return original(payload, start_no=start_no)

    monkeypatch.setattr(replay_module, "events_from_history", track_suffix)
    appended = prediction_events_before(extended, 210, checkpoint_path=checkpoint)
    assert [event.draw_no for event in appended] == draw_nos + [208, 209]
    assert requested_suffixes == [208]


def test_calibration_sliding_context_matches_reference_window_with_missing_rows():
    from lottery.binary_analysis import DrawEvent, ROWS, _row_history_window
    from lottery.numeric_replay import (
        _append_calibration_context_event, _build_calibration_contexts,
        _valid_row_transition,
    )

    events = []
    for index in range(1150):
        rows = {
            row: (None if (index + row_index * 7) % 29 == 0
                  else f"{(index * 13 + row_index * 17) % 256:08b}")
            for row_index, row in enumerate(ROWS)
        }
        events.append(DrawEvent(15000 + index, "U1", rows))

    seed = events[:1050]
    prior_by_installation = {"U1": list(seed)}
    contexts = _build_calibration_contexts(prior_by_installation, {"U1"})
    transition_counts = {
        "U1": {
            row: sum(_valid_row_transition(left, right, row)
                     for left, right in zip(contexts["U1"][row],
                                            list(contexts["U1"][row])[1:]))
            for row in ROWS
        }
    }

    for event in events[1050:]:
        for row in ROWS:
            expected = _row_history_window(prior_by_installation["U1"], row, "U1")
            assert list(contexts["U1"][row]) == expected
        _append_calibration_context_event(contexts, transition_counts, event)
        prior_by_installation["U1"].append(event)


def test_calibration_reconciles_changed_historical_event_without_full_restore(
    tmp_path, monkeypatch
):
    import lottery.numeric_replay as replay_module
    from lottery.numeric_replay import calibration_before

    draw_nos = list(range(14689, 14709))
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]

    def make_history(actual_values):
        return {
            "version": 1,
            "draws": {"nos": draw_nos, "actual": actual_values},
            "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
            "sources": {
                source: {
                    "nos": draw_nos,
                    "numbers": ["1,2,3,4|21,22,23,24"] * len(draw_nos),
                }
                for source in source_names
            },
        }

    history = make_history(["1,2,3,4|21,22,23,24"] * len(draw_nos))
    checkpoint = tmp_path / "numeric_meta_replay_checkpoint.json"
    calibration_before(history, 14709, checkpoint_path=checkpoint)

    changed_actuals = ["1,2,3,4|21,22,23,24"] * len(draw_nos)
    changed_actuals[16] = "5,6,7,8|25,26,27,28"
    changed_history = make_history(changed_actuals)

    restored_sizes = []
    original_restore = replay_module.restore_missing_events

    def track_restore(events, **kwargs):
        restored_sizes.append(len(events))
        return original_restore(events, **kwargs)

    monkeypatch.setattr(replay_module, "restore_missing_events", track_restore)
    diagnostics = []
    calibration_before(
        changed_history, 14709, checkpoint_path=checkpoint,
        diagnostics=lambda phase, status, elapsed, details=None:
            diagnostics.append((phase, status, details)),
    )

    suffix = [
        details for phase, status, details in diagnostics
        if phase == "restore_event_cache_suffix" and status == "completed"
    ]
    assert suffix
    assert suffix[-1]["first_changed_draw"] == draw_nos[16]
    assert suffix[-1]["reused_prefix_events"] == 16
    assert restored_sizes == [4]


def test_calibration_before_resumes_from_incremental_sidecar_checkpoint(
    tmp_path, monkeypatch
):
    import json
    import lottery.numeric_replay as replay_module
    from lottery.numeric_replay import calibration_before

    draw_nos = list(range(14689, 14697))
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    history = {
        "version": 1,
        "draws": {
            "nos": draw_nos,
            "actual": ["1,2,3,4|21,22,23,24"] * len(draw_nos),
        },
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": {
            source: {
                "nos": draw_nos,
                "numbers": ["1,2,3,4|21,22,23,24"] * len(draw_nos),
            }
            for source in source_names
        },
    }
    checkpoint = tmp_path / "numeric_meta_replay_checkpoint.json"
    monkeypatch.setattr(replay_module, "CALIBRATION_CHECKPOINT_EVERY", 2)
    original_predict = replay_module.predict
    calls = 0

    def interrupt_after_checkpoint(history_arg, draw_no, installation, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("simulated calibration interruption")
        return original_predict(
            history_arg, draw_no, installation, *args, **kwargs
        )

    monkeypatch.setattr(replay_module, "predict", interrupt_after_checkpoint)
    with pytest.raises(RuntimeError, match="simulated calibration interruption"):
        calibration_before(history, 14697, checkpoint_path=checkpoint)

    sidecar = checkpoint.with_name(checkpoint.stem + "_calibration.json")
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["last_draw_no"] == 14690

    monkeypatch.setattr(replay_module, "predict", original_predict)
    resumed_progress = []
    resumed = calibration_before(
        history, 14697, checkpoint_path=checkpoint,
        progress=lambda done, total, last_no:
            resumed_progress.append((done, total, last_no)),
    )
    fresh = calibration_before(history, 14697)
    assert resumed == fresh
    assert resumed_progress[0] == (0, 6, 14691)
    assert json.loads(sidecar.read_text(encoding="utf-8"))["last_draw_no"] == 14696


def test_h12_peer_distance_cache_reuses_pairs_without_changing_predictions():
    from lottery.binary_analysis import DrawEvent, ROWS, hypothesis_12

    events = [
        DrawEvent(
            15000 + index, "U1",
            {
                row: f"{(index * 29 + row_index * 17) % 256:08b}"
                for row_index, row in enumerate(ROWS)
            },
        )
        for index in range(20)
    ]
    cache = {}
    for row in ROWS:
        expected = hypothesis_12(events, row, "U1")
        actual = hypothesis_12(
            events, row, "U1", peer_distance_cache=cache
        )
        assert actual == expected
    # Every row shares the same current/candidate event pairs.
    assert len(cache) == len(events) - 1



def test_calibration_before_predicts_only_records_retained_in_each_stream(monkeypatch):
    from types import SimpleNamespace
    import lottery.numeric_replay as replay_module
    from lottery.binary_analysis import ROWS
    from lottery.numeric_replay import calibration_before

    draw_nos = list(range(14689, 14989))
    target_draw = 14989
    draws_by_installation = {}
    for no in draw_nos:
        draws_by_installation.setdefault(
            replay_module.installation_for(no), []
        ).append(no)
    expected_by_installation = {
        installation: values[-50:]
        for installation, values in draws_by_installation.items()
    }
    expected_draws = sorted(
        no for values in expected_by_installation.values() for no in values
    )
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    encoded = "1,2,3,4|21,22,23,24"
    history = {
        "version": 1,
        "draws": {
            "nos": draw_nos,
            "actual": [encoded] * len(draw_nos),
        },
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": {
            source: {"nos": draw_nos, "numbers": [encoded] * len(draw_nos)}
            for source in source_names
        },
    }

    predicted_draws = []

    def fast_predict(_history, draw_no, _installation, _calibration,
                     row_names=ROWS, row_histories=None, **_kwargs):
        predicted_draws.append(draw_no)
        return SimpleNamespace(raw_predictions={
            row: {
                key: SimpleNamespace(bit_probabilities=[0.25] * 8)
                for key in ("10", "12", "7", "5")
            }
            for row in row_names
        })

    monkeypatch.setattr(replay_module, "predict", fast_predict)
    calibration = calibration_before(history, target_draw)

    assert predicted_draws == expected_draws
    assert len(calibration) == len(ROWS) * 50 * len(expected_by_installation)
    for installation, expected in expected_by_installation.items():
        for row in ROWS:
            row_records = [
                record for record in calibration
                if record["row"] == row and record["installation"] == installation
            ]
            assert len(row_records) == 50
            assert [record["draw_no"] for record in row_records] == expected



def test_h5_peer_activity_cache_preserves_predictions():
    from lottery.binary_analysis import DrawEvent, ROWS, hypothesis_5

    events = [
        DrawEvent(
            15000 + index, "U1",
            {
                row: f"{(index * 29 + row_index * 17) % 256:08b}"
                for row_index, row in enumerate(ROWS)
            },
        )
        for index in range(80)
    ]
    cache = {}
    for row in ROWS:
        expected = hypothesis_5(events, row, "U1")
        actual = hypothesis_5(
            events, row, "U1", peer_activity_cache=cache
        )
        assert actual.bits == expected.bits
        assert actual.bit_probabilities == expected.bit_probabilities
        assert actual.diagnostics == expected.diagnostics

    assert len(cache) == len(events)



def test_calibration_checkpoints_advance_fingerprint_incrementally(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    import lottery.numeric_replay as replay_module
    from lottery.binary_analysis import ROWS
    from lottery.numeric_replay import calibration_before

    draw_nos = list(range(14000, 14080))
    target_draw = 14080
    source_names = [
        "final", "analysis_best", "analysis_consensus", "chaos", "godmode", "golden",
        "least", "final_v2", "consensus_v2", "godmode_v2", "least_v2",
    ]
    encoded = "1,2,3,4|21,22,23,24"
    history = {
        "version": 1,
        "draws": {"nos": draw_nos, "actual": [encoded] * len(draw_nos)},
        "blocks": [{"lo": 1, "hi": 20}, {"lo": 21, "hi": 40}],
        "sources": {
            source: {"nos": draw_nos, "numbers": [encoded] * len(draw_nos)}
            for source in source_names
        },
    }

    def fast_predict(_history, _draw_no, _installation, _calibration,
                     row_names=ROWS, **_kwargs):
        return SimpleNamespace(raw_predictions={
            row: {
                key: SimpleNamespace(bit_probabilities=[0.25] * 8)
                for key in ("10", "12", "7", "5")
            }
            for row in row_names
        })

    monkeypatch.setattr(replay_module, "predict", fast_predict)
    original_fingerprint = replay_module._history_prefix_fingerprint
    fingerprint_calls = []

    def counted_fingerprint(payload, through_no):
        fingerprint_calls.append(through_no)
        return original_fingerprint(payload, through_no)

    monkeypatch.setattr(replay_module, "_history_prefix_fingerprint", counted_fingerprint)
    checkpoint = tmp_path / "numeric_meta_replay_checkpoint.json"
    calibration_before(history, target_draw, checkpoint_path=checkpoint)

    # Four checkpoint writes must not each re-hash the growing full history.
    assert len(fingerprint_calls) == 2
    sidecar = checkpoint.with_name(checkpoint.stem + "_calibration.json")
    saved = json.loads(sidecar.read_text(encoding="utf-8"))
    assert saved["last_draw_no"] == draw_nos[-1]
    assert saved["prefix_fingerprint"] == original_fingerprint(history, draw_nos[-1])


def test_predict_reuses_peer_activity_cache_across_calibration_targets():
    from lottery.binary_analysis import DrawEvent, ROWS, predict

    events = [
        DrawEvent(
            15000 + index, "U1",
            {
                row: f"{(index * 29 + row_index * 17) % 256:08b}"
                for row_index, row in enumerate(ROWS)
            },
        )
        for index in range(80)
    ]
    shared_cache = {}
    predict(events, 15080, "U1", raw_only=True, peer_activity_cache=shared_cache)
    assert len(shared_cache) == len(events)
    actual = predict(
        events, 15081, "U1", raw_only=True, peer_activity_cache=shared_cache
    )
    expected = predict(events, 15081, "U1", raw_only=True)
    assert len(shared_cache) == len(events)
    for row in ROWS:
        for model in ("10", "12", "7", "5"):
            assert actual.raw_predictions[row][model].bits == expected.raw_predictions[row][model].bits
            assert (actual.raw_predictions[row][model].bit_probabilities
                    == expected.raw_predictions[row][model].bit_probabilities)


@pytest.mark.parametrize("cut", [5, 13, 17])
def test_incremental_grid_matches_one_pass(cut):
    from lottery.numeric_meta import update_walk_forward
    draws = [_draw(n) for n in range(1, 25)]
    full = train_walk_forward(draws, 12, 5)
    partial = train_walk_forward(draws[:cut], 12, 5)
    updated = update_walk_forward(partial, draws, 12, 5)
    for block in ("0", "1"):
        expected = full["diagnostics"]["U1"][block]
        actual = updated["diagnostics"]["U1"][block]
        for metric in ("walk_forward_draws", "walk_forward_hits", "walk_forward_samples", "walk_forward_brier"):
            assert actual[metric] == pytest.approx(expected[metric])
    assert full["models"] == updated["models"]


def test_reject_out_of_domain_result():
    draw = _draw(42)
    draw["actual"][1][-1] = 50
    with pytest.raises(ValueError, match="outside domain"):
        make_examples([draw])


@pytest.mark.parametrize("target", [299, 300])
def test_numeric_predict_blocks_leaked_coefficients(monkeypatch, data_dir, target):
    import json
    from types import SimpleNamespace
    import lp
    from lottery import history, numeric_meta

    monkeypatch.setattr(history, "load", lambda slug: {"version": 1})
    folder = data_dir / "results" / "4x20"
    folder.mkdir(parents=True)
    (folder / "numeric_meta.json").write_text(json.dumps({"version": numeric_meta.MODEL_VERSION, "last_no": 300}))
    with pytest.raises(SystemExit, match="№300"):
        lp.cmd_numeric_predict(SimpleNamespace(game="4x20", draw_no=target, predictions_json='{"rows":{}}'))
    timing = json.loads((folder / "numeric_predict_timing.json").read_text(encoding="utf-8"))
    assert timing["failed_stage"] == "validate_request"
