from lottery.drawfile import load_game_data
from lottery.games import draws_path, get_game
from lottery.retrain import WARMUP_DRAWS, run_full_retraining
from conftest import random_lotto, write_lotto_file


def test_full_retraining_checks_every_draw_after_first_200(data_dir):
    x = random_lotto(260, 20, 4, seed=71)
    write_lotto_file(draws_path("retrain"), [x])
    data = load_game_data(get_game("retrain"))

    progress = []
    result = run_full_retraining(data, progress.append)

    assert result["status"] == "ok"
    assert result["training"]["count"] == WARMUP_DRAWS == 200
    assert result["evaluation"]["count"] == 60
    assert result["evaluation"]["from_no"] == data.draws[200].no
    assert result["evaluation"]["to_no"] == data.draws[-1].no
    assert result["methods"]
    keys = {row["key"] for row in result["methods"]}
    assert {"analysis_best", "analysis_consensus", "godmode", "chaos", "final", "final_v2", "least", "golden", "consensus_v2", "godmode_v2", "least_v2"} <= keys
    assert any(key.startswith("least_") for key in keys)
    assert all(row["n"] == 60 for row in result["methods"])
    assert len(result["timeline"]) == 60
    assert result["timeline"][0]["no"] == data.draws[200].no
    assert result["timeline"][-1]["no"] == data.draws[-1].no
    assert {row["key"] for row in result["next"]} == {row["key"] for row in result["methods"]}
    assert result["comparison"]["before_methods"] > 0
    assert result["comparison"]["after_methods"] == len(result["methods"])
    assert next(row for row in result["methods"] if row["key"] == "hot_all")["before"]["mean_hits"] is not None
    assert progress


def test_full_retraining_requires_more_than_200_draws(data_dir):
    x = random_lotto(200, 20, 4, seed=72)
    write_lotto_file(draws_path("retrain-short"), [x])
    data = load_game_data(get_game("retrain-short"))
    result = run_full_retraining(data)
    assert result["status"] == "insufficient"
