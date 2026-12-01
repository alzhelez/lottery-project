"""Полное walk-forward переобучение всех стандартных методов после первых 200 тиражей."""
from __future__ import annotations

import numpy as np

from .evaluate import Evaluator, metrics
from .models import Model, consensus_votes, standard_models, top_k
from .models_extra import leaders_ensemble
from .stats import holm


WARMUP_DRAWS = 200
TIMELINE_ROWS = 100


def run_full_retraining(data, progress=None) -> dict:
    """Обучающий префикс — первые 200 тиражей; каждый следующий прогноз причинный.

    Все стандартные модели формируют последовательность прогнозов, рассчитанную только
    по истории до соответствующего тиража. Дополнительно считаются консенсус и ансамбль
    трёх лидеров. Для каждого метода сохраняется сводка на всём OOS-отрезке, а для UI —
    последние 100 проверенных тиражей и прогноз на следующий.
    """
    if data.T <= WARMUP_DRAWS:
        return {"status": "insufficient", "message": f"Нужно больше {WARMUP_DRAWS} тиражей; сейчас {data.T}."}

    ev = Evaluator(data)
    models = standard_models()
    picks_by_key: dict[str, list[np.ndarray]] = {}
    hits_by_key: dict[str, np.ndarray] = {}
    model_by_key: dict[str, Model] = {}

    for i, model in enumerate(models, 1):
        if progress:
            progress({"stage": "models", "done": i, "total": len(models) + 2, "model": model.title})
        picks = ev.picks(model)
        picks_by_key[model.key] = picks
        hits_by_key[model.key] = ev.hits(picks)
        model_by_key[model.key] = model

    voters = [m.key for m in models if not m.control]
    if len(voters) >= 3:
        if progress:
            progress({"stage": "ensemble", "done": len(models) + 1, "total": len(models) + 2,
                      "model": "Ансамбль трёх лидеров"})
        leader_picks = leaders_ensemble(
            [picks_by_key[k] for k in voters],
            np.stack([hits_by_key[k] for k in voters]),
            [s.size for s in data.fmt.blocks],
            [s.count for s in data.fmt.blocks],
        )
        leader = Model("leaders_3", "Ансамбль: три лидера", "ensemble", lambda f: np.zeros((f.T + 1, f.N)))
        picks_by_key[leader.key] = leader_picks
        hits_by_key[leader.key] = ev.hits(leader_picks)
        model_by_key[leader.key] = leader

        consensus = []
        for b, spec in enumerate(data.fmt.blocks):
            votes = consensus_votes([picks_by_key[k][b] for k in voters], spec.size)
            consensus.append(top_k(votes, spec.count, seed=31 + b))
        cons = Model("consensus", "Консенсус всех методов", "ensemble", lambda f: np.zeros((f.T + 1, f.N)))
        picks_by_key[cons.key] = consensus
        hits_by_key[cons.key] = ev.hits(consensus)
        model_by_key[cons.key] = cons

    start = WARMUP_DRAWS
    mean0, var0 = ev.mean0[start:], ev.var0[start:]
    rows = []
    candidate_keys = []
    for key, model in model_by_key.items():
        h = hits_by_key[key][start:]
        row = {
            "key": key,
            "title": model.title,
            "family": model.family,
            "control": model.control,
            **metrics(h, mean0, var0),
        }
        rows.append(row)
        if not model.control:
            candidate_keys.append(key)

    adjusted = holm([next(r["p_better"] for r in rows if r["key"] == k) for k in candidate_keys])
    for key, p_adj in zip(candidate_keys, adjusted):
        next(r for r in rows if r["key"] == key)["p_adjusted"] = float(p_adj)
    rows.sort(key=lambda r: r["mean_hits"], reverse=True)

    # Последние 100 строк — подробный журнал; все строки от 201-го до последнего
    # уже учтены в метриках выше, без выборки и без пропуска промежуточных тиражей.
    timeline = []
    for t in range(max(start, data.T - TIMELINE_ROWS), data.T):
        actual = [
            sorted(int(v) + spec.lo for v in np.flatnonzero(x[t]))
            for x, spec in zip(data.matrices, data.fmt.blocks)
        ]
        method_rows = []
        for key, model in model_by_key.items():
            nums = ev.numbers(picks_by_key[key], t)
            method_rows.append({
                "key": key,
                "title": model.title,
                "numbers": nums,
                "hits": int(hits_by_key[key][t]),
            })
        timeline.append({
            "no": data.draws[t].no,
            "date": data.draws[t].date,
            "actual": actual,
            "methods": method_rows,
        })

    next_rows = [
        {"key": key, "title": model_by_key[key].title, "numbers": ev.numbers(picks_by_key[key], data.T)}
        for key in model_by_key
    ]
    baseline_mean = float(mean0.mean())
    candidates = [row for row in rows if not row["control"]] or rows
    best = max(candidates, key=lambda row: row["mean_hits"]) if candidates else None
    return {
        "status": "ok",
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "game": data.game.slug,
        "title": data.game.title,
        "draws": data.T,
        "warmup": WARMUP_DRAWS,
        "training": {
            "count": WARMUP_DRAWS,
            "from_no": data.draws[0].no,
            "to_no": data.draws[WARMUP_DRAWS - 1].no,
        },
        "evaluation": {
            "count": data.T - WARMUP_DRAWS,
            "from_no": data.draws[WARMUP_DRAWS].no,
            "to_no": data.draws[-1].no,
            "baseline_mean": baseline_mean,
        },
        "methods": rows,
        "best": best["key"] if best else None,
        "next": next_rows,
        "timeline": timeline,
        "timeline_note": f"Подробности последних {len(timeline)} тиражей; сводные метрики рассчитаны по всем {data.T - WARMUP_DRAWS} тиражам после обучения.",
    }
