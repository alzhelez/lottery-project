"""Walk-forward meta-model tests."""
from lottery.binary_analysis import DrawEvent, ROWS, installation_for
from lottery.binary_meta import predict_meta, train_walk_forward


def test_walk_forward_meta_model_uses_prior_draws_and_predicts_masks():
    events = []
    for draw_no in range(14689, 14739):
        rows = {}
        for index, row in enumerate(ROWS):
            bits = "".join(
                "1" if ((draw_no + index * 3 + bit * 5) % (7 + bit % 3)) < 3 else "0"
                for bit in range(8)
            )
            rows[row] = bits
        events.append(DrawEvent(draw_no, installation_for(draw_no), rows))

    model = train_walk_forward(events, start_no=14689)
    assert model["version"] == 1
    assert model["first_no"] == 14689
    assert model["last_no"] == 14738
    assert model["rows"]["ФП"]["U1"]["samples"] + model["rows"]["ФП"]["U2"]["samples"] == 50
    assert "LEGACY" not in model["rows"]["ФП"]

    result = predict_meta(events, 14739, installation_for(14739), model)
    assert result["draw_no"] == 14739
    assert set(result["rows"]) == set(ROWS)
    assert all(len(item["bits"]) == 8 for item in result["rows"].values())
    assert all("actual" not in item for item in result["rows"].values())




def test_incremental_update_matches_full_walk_forward_retraining():
    from lottery.binary_meta import update_walk_forward

    events = []
    for draw_no in range(14689, 14749):
        rows = {}
        for index, row in enumerate(ROWS):
            bits = "".join(
                "1" if ((draw_no * 3 + index * 7 + bit * 2) % (9 + bit % 3)) < 4 else "0"
                for bit in range(8)
            )
            rows[row] = bits
        events.append(DrawEvent(draw_no, installation_for(draw_no), rows))

    initial = train_walk_forward(events[:40], start_no=14689)
    updated = update_walk_forward(initial, events)
    rebuilt = train_walk_forward(events, start_no=14689)

    assert updated["first_no"] == rebuilt["first_no"] == 14689
    assert updated["last_no"] == rebuilt["last_no"] == 14748
    assert updated["draws"] == rebuilt["draws"] == 60
    assert updated["rows"] == rebuilt["rows"]
    assert updated["calibration"] == rebuilt["calibration"]
    assert updated["update_count"] == 1


def test_incremental_update_rejects_replayed_or_missing_draws():
    import pytest
    from lottery.binary_meta import update_walk_forward

    event = DrawEvent(14689, installation_for(14689), {row: "01010101" for row in ROWS})
    model = train_walk_forward([event], start_no=14689)
    with pytest.raises(ValueError, match="No new draws"):
        update_walk_forward(model, [event])


def test_incremental_update_does_not_train_on_restored_masks():
    from lottery.binary_meta import update_walk_forward

    first = DrawEvent(14689, installation_for(14689), {row: "01010101" for row in ROWS})
    restored = DrawEvent(14690, installation_for(14690),
                         {row: "11110000" for row in ROWS}, restored_rows=("ФП",))
    initial = train_walk_forward([first], start_no=14689)
    updated = update_walk_forward(initial, [first, restored])
    assert "U2" not in updated["rows"]["ФП"]
    assert updated["rows"]["ЛМА"]["U2"]["samples"] == 1



def test_binary_diagnostics_uses_chronological_holdout_and_reports_coefficients():
    from lottery.binary_meta import build_diagnostics

    events = []
    for draw_no in range(14689, 14789):
        rows = {}
        for index, row in enumerate(ROWS):
            rows[row] = "".join(
                "1" if ((draw_no * 5 + index * 3 + bit * 7) % (13 + bit % 3)) < 6 else "0"
                for bit in range(8)
            )
        events.append(DrawEvent(draw_no, installation_for(draw_no), rows))

    model = train_walk_forward(events, start_no=14689)
    diagnostics = build_diagnostics(model, holdout_fraction=0.2)

    assert diagnostics["trained_through"] == 14788
    assert diagnostics["holdout_fraction"] == 0.2
    group = diagnostics["rows"]["ФП"]["U1"]
    assert group["samples"] > 40
    assert group["holdout_from"] is not None
    assert group["meta_brier"] is not None
    assert len(group["meta_bits"]) == 8
    assert all(bit["holdout_samples"] > 0 for bit in group["meta_bits"])
    assert all(bit["coefficient"] is not None for bit in group["meta_bits"])
    assert group["base_models"]["10"]["brier"] is not None


def test_logistic_meta_fit_returns_coefficients_for_both_classes():
    from lottery.binary_meta import _fit_logistic

    samples = [
        {
            "features": [float((index + bit) % 2) for bit in range(40)],
            "actual": "".join("1" if (index + bit) % 2 else "0" for bit in range(8)),
        }
        for index in range(60)
    ]
    fitted = _fit_logistic(samples, 0)
    assert fitted is not None
    assert len(fitted["coef"]) == 40
    assert fitted["samples"] == 60
