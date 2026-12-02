"""Tests for causal binary forecasting primitives."""
from lottery.binary_analysis import (
    DrawEvent, ROWS, format_value, hypothesis_10, hypothesis_7,
    installation_for, predict, validate_value,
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
