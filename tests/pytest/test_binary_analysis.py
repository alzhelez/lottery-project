"""Tests for causal binary forecasting primitives."""
from lottery.binary_analysis import (
    DrawEvent, ModelPrediction, ROWS, encode_hit_mask, events_from_history, format_value,
    hypothesis_10, hypothesis_7, installation_for, predict, restore_missing_events, validate_value,
)


def event(no, value="00000000", installation="U1", rows=None):
    data = {row: value for row in ROWS}
    if rows:
        data.update(rows)
    return DrawEvent(no, installation, data)


def test_missing_is_not_the_eight_zero_observation():
    assert validate_value(None) is None
    assert validate_value("0000/0000") == "00000000"
    assert format_value("00000000") == "0000/0000"


def test_installation_cycle_and_legacy_boundary():
    assert installation_for(14688) == "LEGACY"
    assert installation_for(14689) == "U1"
    assert installation_for(14690) == "U2"
    assert installation_for(14691) == "U2"


def test_markov_does_not_bridge_missing_values():
    history = [
        event(1, "00000000", rows={"ФП": "00000000"}),
        event(2, "00000000", rows={"ФП": None}),
        event(3, "11111111", rows={"ФП": "11111111"}),
    ]
    prediction = hypothesis_10(history, "ФП", "U1")
    assert prediction.diagnostics["transitions"] == 0
    assert prediction.diagnostics["fallback"] is True


def test_conditional_full_state_fallback_is_explicit():
    history = [
        event(1, "00000000"),
        event(2, "11111111"),
        event(3, "00110011"),
        event(4, "01010101"),
    ]
    prediction = hypothesis_7(history, "ФП", "U1")
    assert prediction.bits == "01010101"
    assert prediction.diagnostics["fallback_used"] is True


def test_predict_keeps_raw_and_limited_predictions_separate():
    history = [event(i, "00000000") for i in range(1, 8)]
    result = predict(history, 8, "U1")
    assert set(result.raw_predictions) == set(ROWS)
    assert set(result.final_predictions) == set(ROWS)
    assert all(set(models) == {"5", "7", "10", "12", "14"}
               for models in result.raw_predictions.values())
    for method in ("5", "7", "10", "12", "14"):
        raw_zeros = sum(result.raw_predictions[row][method].bits == "00000000" for row in ROWS)
        final_zeros = sum(result.final_predictions[row][method].bits == "00000000" for row in ROWS)
        assert final_zeros <= 5
        if raw_zeros > 5:
            assert result.zero_limiter[method]["limited_rows"]



def test_history_conversion_preserves_missing_sources_and_installation():
    payload = {
        "version": 1,
        "draws": {"nos": [14689, 14690], "actual": ["1,2,3,4|5,6,7,8", "1,2,3,4|5,6,7,8"]},
        "sources": {
            "final": {"nos": [14689], "numbers": ["1,9,10,11|5,9,10,11"]},
        },
    }
    events = events_from_history(payload)
    assert [event.installation for event in events] == ["U1", "U2"]
    assert events[0].rows["ФП"] == "10001000"
    assert events[0].rows["ЛМА"] is None
    assert events[1].rows["ФП"] is None


def test_hit_mask_rejects_non_four_by_four_formats():
    assert encode_hit_mask("1,2,3|4,5,6", "1,2,3|4,5,6") is None
    assert encode_hit_mask("1,2,3,4|5,6,7,8", "1,2,3,4|5,6,7,8") == "11111111"



def test_missing_mask_is_restored_only_by_causal_model_agreement(monkeypatch):
    import lottery.binary_analysis as binary

    def agreed(*args, **kwargs):
        return ModelPrediction("01010101", [0.8] * 8, 0.01, {"fallback": False, "fallback_used": False})

    monkeypatch.setattr(binary, "hypothesis_10", agreed)
    monkeypatch.setattr(binary, "hypothesis_12", agreed)
    monkeypatch.setattr(binary, "hypothesis_7", agreed)
    monkeypatch.setattr(binary, "hypothesis_5", agreed)
    history = []
    for draw_no in range(1, 7):
        values = {row: "11111111" for row in ROWS}
        if draw_no == 6:
            values["ФП"] = None
        history.append(DrawEvent(draw_no, "U1", values))

    restored = restore_missing_events(history)
    assert restored[-1].rows["ФП"] == "01010101"
    assert "ФП" in restored[-1].restored_rows

def test_restoration_is_equivalent_when_other_installations_are_filtered(monkeypatch):
    import lottery.binary_analysis as binary

    def agreed(*args, **kwargs):
        return ModelPrediction("01010101", [0.8] * 8, 0.01,
                               {"fallback": False, "fallback_used": False})

    monkeypatch.setattr(binary, "hypothesis_10", agreed)
    monkeypatch.setattr(binary, "hypothesis_12", agreed)
    monkeypatch.setattr(binary, "hypothesis_7", agreed)
    monkeypatch.setattr(binary, "hypothesis_5", agreed)

    history = []
    for draw_no in range(1, 13):
        installation = "U1" if draw_no % 2 else "U2"
        values = {row: "11111111" for row in ROWS}
        if draw_no == 11:
            values["ФП"] = None
        history.append(DrawEvent(draw_no, installation, values))

    full = restore_missing_events(history)
    u1_only = restore_missing_events(
        [item for item in history if item.installation == "U1"]
    )
    full_target = next(item for item in full if item.draw_no == 11)
    filtered_target = next(item for item in u1_only if item.draw_no == 11)
    assert full_target.rows["ФП"] == filtered_target.rows["ФП"] == "01010101"
    assert full_target.restored_rows == filtered_target.restored_rows




def test_prediction_uses_only_latest_50_calibration_records_per_row():
    from lottery.binary_analysis import DrawEvent, ROWS, predict

    events = [
        DrawEvent(no, "U1", {row: format((no * 17 + index) % 256, "08b") for index, row in enumerate(ROWS)})
        for no in range(1, 120)
    ]
    calibration = []
    for no in range(1, 100):
        for index, row in enumerate(ROWS):
            calibration.append({
                "draw_no": no,
                "row": row,
                "installation": "U1",
                "actual": format((no + index) % 256, "08b"),
                "probabilities": {
                    key: [((no + index + bit + model_index) % 10) / 10 for bit in range(8)]
                    for model_index, key in enumerate(("10", "12", "7", "5"))
                },
            })
    full = predict(events, 120, "U1", calibration)
    recent = predict(events, 120, "U1", calibration[-50 * len(ROWS):])
    for row in ROWS:
        assert full.final_predictions[row]["14"].bits == recent.final_predictions[row]["14"].bits
        assert full.final_predictions[row]["14"].bit_probabilities == recent.final_predictions[row]["14"].bit_probabilities



def test_row_history_window_preserves_1000_valid_transitions_with_sparse_rows():
    from lottery.binary_analysis import DrawEvent, _adjacent_transitions, _row_history_window

    events = [
        DrawEvent(no, "U1", {"ФП": "00000000" if no % 3 in (0, 1) else None})
        for no in range(1, 4001)
    ]
    full_transitions = _adjacent_transitions(events, "ФП", "U1")
    context = _row_history_window(events, "ФП", "U1")
    assert len(context) > 1001
    assert _adjacent_transitions(context, "ФП", "U1")[-1000:] == full_transitions[-1000:]



def test_rolling_restoration_context_matches_full_history_window(monkeypatch):
    import lottery.binary_analysis as binary

    seen = []

    def agreed(history, row, installation, *args, **kwargs):
        seen.append((row, [item.draw_no for item in history]))
        return ModelPrediction("01010101", [0.8] * 8, 0.01,
                               {"fallback": False, "fallback_used": False})

    monkeypatch.setattr(binary, "hypothesis_10", agreed)
    monkeypatch.setattr(binary, "hypothesis_12", agreed)
    monkeypatch.setattr(binary, "hypothesis_7", agreed)
    monkeypatch.setattr(binary, "hypothesis_5", agreed)

    history = []
    for no in range(1, 2600):
        rows = {row: ("00000000" if (no + index) % 4 != 0 else None)
                for index, row in enumerate(ROWS)}
        if no in (1200, 1800, 2599):
            rows["ФП"] = None
        history.append(DrawEvent(no, "U1", rows))

    optimized = restore_missing_events(history)
    for no in (1200, 1800, 2599):
        target = next(item for item in optimized if item.draw_no == no)
        full_prior = [item for item in optimized if item.draw_no < no]
        expected = binary._row_history_window(full_prior, "ФП", "U1")
        actual = next(items for row, items in reversed(seen) if row == "ФП")
        if no == 2599:
            assert actual == [item.draw_no for item in expected]
    assert optimized[-1].rows["ФП"] == "01010101"
