"""Installation-aware numeric meta-model over five ready-made hypotheses.

The two game blocks are fitted and ranked independently. Training examples are
created from causal historical replays; the actual draw is used only as a label.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
from math import exp
from typing import Mapping, Sequence

MODEL_VERSION = 3
HYPOTHESES = ("5", "7", "10", "12", "14")
PICKS_PER_BLOCK = 4
FEATURE_COUNT = 8


def _validate_blocks(blocks: Sequence[Sequence[int]], *, label: str,
                     exact_four: bool = False) -> list[list[int]]:
    if len(blocks) != 2:
        raise ValueError(f"{label}: expected exactly two blocks")
    result = []
    for index, block in enumerate(blocks):
        values = [int(value) for value in block]
        if len(set(values)) != len(values):
            raise ValueError(f"{label}: block {index + 1} contains duplicate numbers")
        if exact_four and len(values) != PICKS_PER_BLOCK:
            raise ValueError(f"{label}: block {index + 1} must contain exactly four numbers")
        result.append(sorted(values))
    return result


def candidate_features(number: int, block_index: int,
                       hypothesis_predictions: Mapping[str, Sequence[Sequence[int]]],
                       prior_actuals: Sequence[Sequence[Sequence[int]]]) -> list[float]:
    """Causal features for a candidate number in one block."""
    return _features(number, block_index, hypothesis_predictions, _counts(prior_actuals, block_index))


def _counts(prior, index):
    blocks = [draw[index] for draw in prior if len(draw) == 2]
    recent = [draw[index] for draw in prior[-100:] if len(draw) == 2]
    return (Counter(n for b in recent for n in set(b)), len(recent),
            Counter(n for b in blocks for n in set(b)), len(blocks))


def _features(number, block_index, hypothesis_predictions, counts):
    membership = []
    for hypothesis in HYPOTHESES:
        blocks = hypothesis_predictions.get(hypothesis)
        if blocks is None or len(blocks) != 2:
            raise ValueError(f"Missing numeric prediction for hypothesis {hypothesis}")
        membership.append(float(number in blocks[block_index]))
    recent, size, lifetime, total = counts
    recent_rate = recent[number] / max(1, size)
    lifetime_rate = lifetime[number] / max(1, total)
    return membership + [sum(membership), recent_rate, lifetime_rate]


def make_examples(draws: Sequence[Mapping]) -> dict[str, dict[str, list[dict]]]:
    """Build per-installation, per-block candidate labels using prior draws only."""
    ordered = sorted(draws, key=lambda item: int(item["draw_no"]))
    windows = defaultdict(deque)
    recent, lifetime, totals = defaultdict(Counter), defaultdict(Counter), Counter()
    output: dict[str, dict[str, list[dict]]] = defaultdict(lambda: {"0": [], "1": []})
    for draw in ordered:
        installation = str(draw.get("installation") or "LEGACY")
        predictions = {
            key: _validate_blocks(draw["predictions"][key], label=f"hypothesis {key}")
            for key in HYPOTHESES
        }
        actual = _validate_blocks(draw["actual"], label="actual result", exact_four=True)
        domain = draw.get("domain")
        if domain is None or len(domain) != 2:
            raise ValueError("Each training draw must provide the full candidate domain for both blocks")
        for block_index in range(2):
            candidates = sorted({int(n) for n in domain[block_index]})
            if len(candidates) < PICKS_PER_BLOCK:
                raise ValueError(f"domain block {block_index + 1} has fewer than four candidates")
            if not set(actual[block_index]).issubset(candidates):
                raise ValueError(f"draw {draw['draw_no']}: actual outside domain of block {block_index + 1}")
            key = installation, block_index
            window = windows[key]
            counts = recent[key], len(window), lifetime[key], totals[key]
            for number in candidates:
                output[installation][str(block_index)].append({
                    "draw_no": int(draw["draw_no"]),
                    "features": _features(number, block_index, predictions, counts),
                    "label": int(number in actual[block_index]),
                    "number": number,
                })
            if len(window) == 100:
                recent[key].subtract(window.popleft())
            window.append(actual[block_index])
            recent[key].update(actual[block_index])
            lifetime[key].update(actual[block_index])
            totals[key] += 1
    return dict(output)


def _fit(samples: Sequence[Mapping]) -> dict | None:
    if len(samples) < 80 or len({int(item["label"]) for item in samples}) < 2:
        return None
    try:
        from sklearn.linear_model import LogisticRegression
        model = LogisticRegression(C=0.5, solver="liblinear", max_iter=500,
                                   intercept_scaling=10, random_state=17)
        model.fit([item["features"] for item in samples],
                  [int(item["label"]) for item in samples])
        return {"coef": [float(v) for v in model.coef_[0]],
                "intercept": float(model.intercept_[0]), "samples": len(samples)}
    except (ImportError, ValueError):
        return None


def _probability(features: Sequence[float], fitted: Mapping) -> float:
    z = float(fitted["intercept"]) + sum(float(w) * float(v)
        for w, v in zip(fitted["coef"], features))
    if z >= 0:
        return 1.0 / (1.0 + exp(-z))
    e = exp(z)
    return e / (1.0 + e)


def _hits(rows, fitted):
    ranked = sorted(rows, key=lambda r: (-_probability(r["features"], fitted), r["number"]))
    return sum(int(r["label"]) for r in ranked[:PICKS_PER_BLOCK])


def train_walk_forward(draws: Sequence[Mapping], min_train_draws: int = 30,
                       refit_every: int = 50, progress=None) -> dict:
    """Expanding-window evaluation; refit only on earlier draws, then fit final models."""
    if min_train_draws < 2 or refit_every < 1:
        raise ValueError("min_train_draws must be >= 2 and refit_every >= 1")
    ordered = sorted(draws, key=lambda item: int(item["draw_no"]))
    examples = make_examples(ordered)
    models: dict[str, dict | None] = {}
    diagnostics: dict[str, dict] = {}
    installations = sorted(examples)
    total_steps = sum(len({int(item["draw_no"]) for item in examples[installation][block]})
                      for installation in installations for block in ("0", "1"))
    completed_steps = 0
    for installation in installations:
        models[installation] = {}
        diagnostics[installation] = {}
        for block in ("0", "1"):
            rows = examples[installation][block]
            draw_nos = sorted({int(item["draw_no"]) for item in rows})
            scores = []
            hits = 0
            evaluated_draws = 0
            fitted = None
            train_rows = []
            rows_by_draw: dict[int, list[dict]] = defaultdict(list)
            for item in rows:
                rows_by_draw[int(item["draw_no"])].append(item)
            for index, draw_no in enumerate(draw_nos):
                target_rows = rows_by_draw[draw_no]
                if index < min_train_draws:
                    train_rows.extend(target_rows)
                    completed_steps += 1
                    if progress and (completed_steps % 25 == 0 or completed_steps == total_steps):
                        progress(completed_steps, total_steps, installation, block)
                    continue
                if fitted is None or (index - min_train_draws) % refit_every == 0:
                    fitted = _fit(train_rows)
                if fitted:
                    scores.extend((_probability(item["features"], fitted) - int(item["label"])) ** 2
                                  for item in target_rows)
                    hits += _hits(target_rows, fitted)
                    evaluated_draws += 1
                train_rows.extend(target_rows)
                completed_steps += 1
                if progress and (completed_steps % 25 == 0 or completed_steps == total_steps):
                    progress(completed_steps, total_steps, installation, block)
            models[installation][block] = _fit(rows)
            diagnostics[installation][block] = {
                "draws": len(draw_nos), "walk_forward_draws": evaluated_draws,
                "walk_forward_hits": hits,
                "walk_forward_samples": len(scores),
                "walk_forward_brier": sum(scores) / len(scores) if scores else None,
                "min_train_draws": min_train_draws, "refit_every": refit_every,
            }
    return {
        "version": MODEL_VERSION,
        "first_no": min((int(d["draw_no"]) for d in ordered), default=None),
        "last_no": max((int(d["draw_no"]) for d in ordered), default=None),
        "draws": len(ordered), "installations": installations,
        "models": models, "diagnostics": diagnostics,
    }


def update_walk_forward(existing: Mapping, draws: Sequence[Mapping],
                        min_train_draws: int = 30, refit_every: int = 50,
                        progress=None) -> dict:
    """Append new causal examples without replaying or re-evaluating old targets.

    Existing walk-forward diagnostics are retained. New targets are scored using
    the last model trained strictly before them; coefficients are periodically
    refitted on the accumulated examples and finalized once at the end.
    """
    if existing.get("version") != MODEL_VERSION:
        raise ValueError("Unsupported numeric meta-model version; perform a full initial training")
    if min_train_draws < 2 or refit_every < 1:
        raise ValueError("min_train_draws must be >= 2 and refit_every >= 1")
    ordered = sorted(draws, key=lambda item: int(item["draw_no"]))
    if not ordered:
        return dict(existing)
    old_last_no = int(existing.get("last_no") or 0)
    if max(int(item["draw_no"]) for item in ordered) <= old_last_no:
        return dict(existing)

    examples = make_examples(ordered)
    models = {key: dict(value) for key, value in (existing.get("models") or {}).items()}
    diagnostics = {key: dict(value) for key, value in (existing.get("diagnostics") or {}).items()}
    installations = sorted(set(models) | set(examples))
    total_steps = sum(len({int(item["draw_no"]) for item in examples.get(inst, {}).get(block, [])
                           if int(item["draw_no"]) > old_last_no})
                      for inst in installations for block in ("0", "1"))
    completed_steps = 0

    # A newly appearing installation has no prior coefficients. It is safest to
    # initialize its causal diagnostics with the normal expanding-window routine.
    if any(inst not in models for inst in installations):
        return train_walk_forward(ordered, min_train_draws=min_train_draws,
                                  refit_every=refit_every, progress=progress)

    for installation in installations:
        models.setdefault(installation, {})
        diagnostics.setdefault(installation, {})
        for block in ("0", "1"):
            rows = examples.get(installation, {}).get(block, [])
            draw_nos = sorted({int(item["draw_no"]) for item in rows})
            new_draw_nos = [no for no in draw_nos if no > old_last_no]
            if not new_draw_nos:
                continue
            rows_by_draw: dict[int, list[dict]] = defaultdict(list)
            for item in rows:
                rows_by_draw[int(item["draw_no"])].append(item)
            fitted = None
            previous_diag = diagnostics[installation].get(block, {})
            old_samples = int(previous_diag.get("walk_forward_samples") or 0)
            old_draws = int(previous_diag.get("walk_forward_draws") or 0)
            old_brier = previous_diag.get("walk_forward_brier")
            score_sum = (float(old_brier) * old_samples) if old_brier is not None else 0.0
            hits = previous_diag.get("walk_forward_hits", 0)
            added_scores = 0
            added_draws = 0

            # Match the expanding-window grid even when the update splits a refit interval.
            start = len(draw_nos) - len(new_draw_nos)
            for index, draw_no in enumerate(new_draw_nos, start):
                target_rows = rows_by_draw[draw_no]
                if index >= min_train_draws:
                    phase = (index - min_train_draws) % refit_every
                    if fitted is None or phase == 0:
                        cutoff = index - phase if index == start else index
                        fitted = _fit([row for no in draw_nos[:cutoff] for row in rows_by_draw[no]])
                        if not fitted and cutoff < index:
                            fitted = _fit([row for no in draw_nos[:index] for row in rows_by_draw[no]])
                if fitted:
                    batch = [(_probability(item["features"], fitted) - int(item["label"])) ** 2
                             for item in target_rows]
                    score_sum += sum(batch)
                    added_scores += len(batch)
                    hits += _hits(target_rows, fitted)
                    added_draws += 1
                completed_steps += 1
                if progress and (completed_steps % 25 == 0 or completed_steps == total_steps):
                    progress(completed_steps, total_steps, installation, block)

            # Final deployment coefficients are fitted once on all available
            # examples. Historical replay and old walk-forward targets are not repeated.
            models[installation][block] = _fit(rows)
            total_samples = old_samples + added_scores
            diagnostics[installation][block] = {
                **previous_diag,
                "draws": len(draw_nos),
                "walk_forward_draws": old_draws + added_draws,
                "walk_forward_hits": hits,
                "walk_forward_samples": total_samples,
                "walk_forward_brier": score_sum / total_samples if total_samples else None,
                "min_train_draws": min_train_draws,
                "refit_every": refit_every,
                "incremental_draws": len(new_draw_nos),
                "evaluation_mode": "causal_incremental",
            }

    return {
        **dict(existing),
        "version": MODEL_VERSION,
        "first_no": min(int(item["draw_no"]) for item in ordered),
        "last_no": max(int(item["draw_no"]) for item in ordered),
        "draws": len(ordered),
        "installations": installations,
        "models": models,
        "diagnostics": diagnostics,
        "incremental_from": old_last_no,
        "incremental_draws": sum(1 for item in ordered if int(item["draw_no"]) > old_last_no),
    }


def predict_next(model: Mapping, hypothesis_predictions: Mapping[str, Sequence[Sequence[int]]],
                 prior_actuals: Sequence[Sequence[Sequence[int]]],
                 domains: Sequence[Sequence[int]], installation: str) -> dict:
    """Return exactly four independently selected numbers in each block."""
    if model.get("version") != MODEL_VERSION:
        raise ValueError("Unsupported numeric meta-model version; retrain the numeric model")
    predictions = {
        key: _validate_blocks(hypothesis_predictions[key], label=f"hypothesis {key}")
        for key in HYPOTHESES
    }
    if len(domains) != 2:
        raise ValueError("domains must contain exactly two blocks")
    fitted_by_block = model.get("models", {}).get(installation, {})
    output, probabilities = [], []
    for block_index, domain in enumerate(domains):
        fitted = fitted_by_block.get(str(block_index))
        counts = _counts(prior_actuals, block_index)
        ranked = []
        for number in sorted({int(value) for value in domain}):
            features = _features(number, block_index, predictions, counts)
            probability = _probability(features, fitted) if fitted else sum(features[:5]) / len(HYPOTHESES)
            ranked.append((probability, number))
        ranked.sort(key=lambda item: (item[0], -item[1]), reverse=True)
        chosen = sorted(number for _, number in ranked[:PICKS_PER_BLOCK])
        if len(chosen) != PICKS_PER_BLOCK:
            raise ValueError(f"Block {block_index + 1} domain has fewer than four candidates")
        output.append(chosen)
        probabilities.append([{"number": number, "probability": probability if fitted else None,
                               "vote_share": None if fitted else probability}
                              for probability, number in ranked])
    return {"draw_no": None, "installation": installation, "blocks": output,
            "formatted": ",".join(map(str, output[0])) + "|" + ",".join(map(str, output[1])),
            "probabilities": probabilities, "trained_through": model.get("last_no")}
