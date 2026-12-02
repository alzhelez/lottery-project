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
