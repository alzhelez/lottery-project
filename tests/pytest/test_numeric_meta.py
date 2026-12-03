from __future__ import annotations

import pytest

from lottery.numeric_meta import (
    HYPOTHESES,
    candidate_features,
    make_examples,
    predict_next,
    train_walk_forward,
)


def _draw(draw_no: int) -> dict:
    predictions = {
        key: [
            [1 + (draw_no + index) % 8, 2 + (draw_no + index) % 8,
             3 + (draw_no + index) % 8, 4 + (draw_no + index) % 8],
            [11 + (draw_no + index) % 8, 12 + (draw_no + index) % 8,
             13 + (draw_no + index) % 8, 14 + (draw_no + index) % 8],
        ]
        for index, key in enumerate(HYPOTHESES)
    }
    return {
        "draw_no": draw_no,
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


def test_training_requires_fixed_domains_and_does_not_infer_domain_from_actuals():
    draw = _draw(1)
    del draw["domain"]
    with pytest.raises(ValueError, match="full candidate domain"):
        make_examples([draw])


def test_walk_forward_holdout_is_chronological_and_models_are_block_specific():
    draws = [_draw(number) for number in range(1, 41)]
    model = train_walk_forward(draws, holdout_fraction=0.2)
    assert model["first_no"] == 1
    assert model["last_no"] == 40
    assert model["diagnostics"]["0"]["holdout_from"] > 1
    assert model["diagnostics"]["1"]["holdout_from"] > 1
    assert set(model["models"]) == {"0", "1"}


def test_prediction_returns_four_numbers_per_independent_block():
    draws = [_draw(number) for number in range(1, 41)]
    model = train_walk_forward(draws)
    result = predict_next(
        model,
        _draw(41)["predictions"],
        [[[1, 3, 5, 7], [11, 13, 15, 17]]],
        [list(range(1, 9)), list(range(11, 19))],
    )
    assert len(result["blocks"]) == 2
    assert all(len(block) == 4 and len(set(block)) == 4 for block in result["blocks"])
    assert set(result["blocks"][0]).isdisjoint(set(range(11, 19)))
    assert set(result["blocks"][1]).isdisjoint(set(range(1, 9)))


def test_invalid_hypothesis_block_shape_is_rejected():
    draw = _draw(1)
    draw["predictions"]["5"][1] = [11, 12, 13]
    with pytest.raises(ValueError, match="four unique numbers"):
        make_examples([draw])
