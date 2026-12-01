"""Полный walk-forward проход по всем методам после первых 200 тиражей."""
from __future__ import annotations

import numpy as np

from .evaluate import MIN_TEST, baseline, evaluate_game, metrics
from .least import lower_metrics
from .models import expert_grid, hits, standard_models
from .stats import holm


WARMUP_DRAWS = 200
TIMELINE_ROWS = 100

EXTRA_TITLES = {
    "analysis_best": "Переобучаемый режим: лидер по истории",
    "analysis_consensus": "Консенсус методов",
    "least": "Наименее вероятные: пошаговый выбор",
    "least_consensus": "Консенсус наименее вероятных",
    "golden": "Золотая середина",
    "consensus_v2": "Консенсус v2",
    "godmode_v2": "Переобучаемый режим v2",
    "least_v2": "Наименее вероятные v2",
    "leaders_3": "Ансамбль: голосование трёх лидеров",
}


def _hit_vector(data, picks) -> np.ndarray:
    total = np.zeros(data.T, np.float32)
    for x, p in zip(data.matrices, picks):
        total += hits(x, p)
    return total


def _numbers(data, picks, t: int) -> list[list[int]]:
    return [
        sorted(int(v) + spec.lo for v in picks[b][t])
        for b, spec in enumerate(data.fmt.blocks)
    ]


def _lower(key: str) -> bool:
    return key == "least" or key == "least_v2" or key.startswith("least_")


def run_full_retraining(data, progress=None) -> dict:
    """Первые 200 тиражей — обучающий префикс; каждый последующий проверяется по истории.

    Переиспользуется полный конвейер evaluate_game: индивидуальные модели, динамический выбор
    лидера, консенсус, все анти-методы, «Золотая середина» и v2. Все picks для OOS-отрезка
    причинные; подробный журнал для UI ограничен последними 100 строками.
    """
    if data.T < WARMUP_DRAWS + MIN_TEST:
        required = WARMUP_DRAWS + MIN_TEST
        return {"status": "insufficient", "message": f"Нужно не менее {required} тиражей: {WARMUP_DRAWS} для обучения и {MIN_TEST} для проверки; сейчас {data.T}."}

    # Базовая версия и расширенный пул считаются на одном и том же OOS-отрезке:
    # первые 200 тиражей — единственный начальный обучающий префикс.
    before_analysis = evaluate_game(data, keep_picks=False, warmup=WARMUP_DRAWS)
    from .chaos import chaos_models
    extended = standard_models() + expert_grid(1) + [m for m in chaos_models() if not m.control]
    # Ключи совпадающих стандартных/экспертных моделей объединяем, чтобы один метод
    # не учитывался дважды в голосовании и поправке за множественные проверки.
    models = list({m.key: m for m in extended}.values())
    analysis = evaluate_game(data, progress=progress, models=models, keep_picks=True, warmup=WARMUP_DRAWS)
    if analysis.get("status") != "ok":
        return {"status": analysis.get("status", "insufficient"),
                "message": analysis.get("message", "Не удалось выполнить walk-forward проверку.")}

    saved = analysis.get("_picks") or {}
    all_picks = saved.get("models") or {}
    full_picks = saved.get("full") or {}
    least_picks = saved.get("least_models") or {}
    method_picks: dict[str, list[np.ndarray]] = {
        key: picks for key, picks in all_picks.items() if key != "consensus"
    }
    for key, picks in full_picks.items():
        if picks is not None:
            method_picks[key] = picks
    for key, picks in least_picks.items():
        if key != "random":
            method_picks[key] = picks

    model_info = {row["key"]: row for row in analysis.get("models", [])}
    least_info = {row["key"]: row for row in (analysis.get("least") or {}).get("methods", [])}
    mean0, var0 = baseline(data)
    start = WARMUP_DRAWS
    method_rows = []
    hits_by_key: dict[str, np.ndarray] = {}
    candidate_keys = []
    before_by_key: dict[str, dict] = {}
    for item in before_analysis.get("models", []):
        before_by_key[item["key"]] = {"n": item.get("all", {}).get("n", 0),
            "mean_hits": item.get("all", {}).get("mean_hits"),
            "excess_pct": item.get("all", {}).get("excess_pct")}
    for item in (before_analysis.get("least") or {}).get("methods", []):
        before_by_key[item["key"]] = {"n": item.get("selection", {}).get("n", 0),
            "mean_hits": item.get("selection", {}).get("mean_hits"),
            "excess_pct": item.get("selection", {}).get("deficit_pct")}

    for key, picks in method_picks.items():
        model = model_info.get(key, {})
        anti = least_info.get(key, {})
        lower = _lower(key)
        h = _hit_vector(data, picks)
        hits_by_key[key] = h
        measure = lower_metrics(h[start:], mean0[start:], var0[start:]) if lower else metrics(
            h[start:], mean0[start:], var0[start:])
        title = EXTRA_TITLES.get(key, anti.get("title", model.get("title", key)))
        row = {
            "key": key,
            "title": title,
            "family": model.get("family", "anti" if lower else "ensemble"),
            "control": bool(anti.get("control", model.get("control", False))),
            "direction": "lower" if lower else "higher",
            "before": before_by_key.get(key),
            **measure,
        }
        if lower:
            row["excess_pct"] = measure.get("deficit_pct", -measure.get("excess_pct", 0.0))
            row["p_better"] = measure.get("p_lower", 1.0)
        method_rows.append(row)
        if not row["control"]:
            candidate_keys.append(key)

    adjusted = holm([next(r["p_better"] for r in method_rows if r["key"] == k) for k in candidate_keys])
    for key, p_adj in zip(candidate_keys, adjusted):
        next(r for r in method_rows if r["key"] == key)["p_adjusted"] = float(p_adj)
    method_rows.sort(key=lambda r: r["excess_pct"], reverse=True)
    best_candidates = [r for r in method_rows if not r["control"]] or method_rows
    best = max(best_candidates, key=lambda r: r["excess_pct"]) if best_candidates else None

    timeline = []
    for t in range(max(start, data.T - TIMELINE_ROWS), data.T):
        actual = [
            sorted(int(v) + spec.lo for v in np.flatnonzero(x[t]))
            for x, spec in zip(data.matrices, data.fmt.blocks)
        ]
        method_details = [
            {"key": key, "title": EXTRA_TITLES.get(
                key, least_info.get(key, {}).get("title", model_info.get(key, {}).get("title", key))),
             "numbers": _numbers(data, picks, t), "hits": int(hits_by_key[key][t])}
            for key, picks in method_picks.items()
        ]
        timeline.append({
            "no": data.draws[t].no,
            "date": data.draws[t].date,
            "actual": actual,
            "methods": method_details,
        })

    next_rows = [
        {"key": key, "title": EXTRA_TITLES.get(
            key, least_info.get(key, {}).get("title", model_info.get(key, {}).get("title", key))),
         "numbers": _numbers(data, picks, data.T)}
        for key, picks in method_picks.items()
    ]
    baseline_mean = float(mean0[start:].mean())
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
        "methods": method_rows,
        "comparison": {
            "protocol": "Обе версии проверены на тиражах после первых 200; базовая версия использует стандартный пул, расширенная — стандартные, экспертные и архивные методы.",
            "before_methods": len(before_by_key),
            "after_methods": len(method_rows),
        },
        "best": best["key"] if best else None,
        "next": next_rows,
        "timeline": timeline,
        "timeline_note": f"Сводные метрики рассчитаны по всем {data.T - WARMUP_DRAWS} тиражам после обучения; подробности показаны для последних {len(timeline)}.",
        "analysis_conclusion": analysis.get("conclusion"),
    }
