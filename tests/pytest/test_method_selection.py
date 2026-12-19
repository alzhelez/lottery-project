from types import SimpleNamespace

from lottery import bot, journal, trust
from lottery.selection import Selection, segment


def test_cutoff_sample_and_recovery():
    p = Selection()
    for i in range(29):
        p.observe("U1", "chaos", 1 + i % 2)
    assert not p.excluded("U1", "chaos")
    p.observe("U1", "chaos", 2)
    assert p.excluded("U1", "chaos")
    assert not p.excluded("R", "chaos")
    assert not p.excluded("U2", "chaos")
    for _ in range(100):
        p.observe("U1", "chaos", 2)
    assert p.report()["U1"]["chaos"] == {"mean": 2, "n": 100, "excluded": False}


def test_deduplicate_positive_votes_keep_penalties_and_block_order():
    a, b = [1, 2, 3, 4], [4, 5, 6, 7]
    votes = {"analysis_consensus": [a, b], "godmode": [a[::-1], b], "least": [a, b]}
    assert set(trust.unique_votes(votes, {"godmode": 1}, "final")) == {"godmode", "least"}
    votes["godmode"] = [b, a]
    assert len(trust.unique_votes(votes, {}, "final")) == 3


def test_measurement_only_per_target(data_dir, monkeypatch):
    from lottery import drawfile
    picks = [[1, 2, 3, 4]] * 2
    data = SimpleNamespace(game=SimpleNamespace(slug="4x20"), draws=[SimpleNamespace(no=16000)], fmt=SimpleNamespace(blocks=[]))
    rows = [dict(draw_no=n, source="least_v2", status="checked", draw_date="02.01.2026 10:00",
                 made_at="2026-01-01T10:00:00", numbers=picks, actual=[[5, 6, 7, 8]] * 2)
            for n in range(15689, 16001) if segment(n, "L") == "U1"]
    journal.save("4x20", {"entries": rows})
    new = journal.record_many(data, "least_v2", [(16009, picks), (16010, picks)],
                              mechanisms={16009: "L", 16010: "R"})
    assert new[0]["shadow"] and not new[1].get("shadow")
    monkeypatch.setattr(drawfile, "load_game_data", lambda game: data)
    monkeypatch.setattr(journal, "target_draw", lambda *a: {"no": 16009})
    assert bot.nearest("4x20")[0] == 16010


def test_segment_and_causal_validation():
    assert segment(14689, "L") == "U1" and segment(14690, "L") == "U2"
    assert segment(14690, "R", "01.01.2025 10:00") == "R"
    row = dict(draw_no=14689, source="final", status="checked", draw_date="02.01.2026 10:00",
               made_at="2026-01-01T10:00:00", numbers=[[1, 2, 3, 4]] * 2, actual=[[1, 2, 3, 4]] * 2)
    assert not Selection.from_entries([row], 14689).report()
    assert not Selection.from_entries([row, row], 14690).report()
    assert not Selection.from_entries([{**row, "made_at": "2026-01-03T10:00:00"}], 14690).report()
    assert Selection.from_entries([row], 14690).report()["U1"]["final"]["mean"] == 8


def test_retro_keeps_measurement_when_last_voter_disabled():
    from lottery import history
    nos = list(range(1, 36))
    scorer = SimpleNamespace(
        slug="4x20", specs=[SimpleNamespace(to_dict=lambda: {"lo": 1, "hi": 20})] * 2,
        by_no={n: SimpleNamespace(date="01.01.2026 10:00") for n in nos},
        score=lambda no, picks: (0, 1.6, 1.078),
    )
    forecasts = dict.fromkeys(nos, "1,2,3,4|5,6,7,8")
    rows = {"analysis_consensus": forecasts}
    history.add_final(rows, scorer, {}, nos)
    assert rows["final"] == forecasts
