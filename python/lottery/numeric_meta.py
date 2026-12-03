"""Numeric ensemble meta-model for two independent four-number blocks.

Consumes ready-made numeric forecasts from five hypotheses. It never encodes
binary masks and never mixes the two game blocks.
"""
from __future__ import annotations

from typing import Mapping, Sequence

MODEL_VERSION = 1
HYPOTHESES = ("5", "7", "10", "12", "14")
PICKS_PER_BLOCK = 4


def _validate_blocks(blocks: Sequence[Sequence[int]], *, label: str,
                     exact_four: bool = False) -> list[list[int]]:
    if len(blocks) != 2:
        raise ValueError(f"{label}: expected exactly two blocks")
    result: list[list[int]] = []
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
    """Causal features for one candidate number in one block."""
    membership: list[float] = []
    for hypothesis in HYPOTHESES:
        blocks = hypothesis_predictions.get(hypothesis)
        if blocks is None or len(blocks) != 2:
            raise ValueError(f"Missing numeric prediction for hypothesis {hypothesis}")
        membership.append(float(number in blocks[block_index]))
    recent = [draw[block_index] for draw in prior_actuals[-100:] if len(draw) == 2]
    all_prior = [draw[block_index] for draw in prior_actuals if len(draw) == 2]
    recent_rate = sum(number in block for block in recent) / len(recent) if recent else 0.0
    lifetime_rate = sum(number in block for block in all_prior) / len(all_prior) if all_prior else 0.0
    return membership + [sum(membership), recent_rate, lifetime_rate]


def make_examples(draws: Sequence[Mapping]) -> dict[str, list[dict]]:
    """Build candidate-level examples from chronological draws.

    Each draw has predictions (hypothesis -> two blocks), actual (two blocks),
    and optional domain (two candidate-number lists). Features only use prior
    actual results; the current result is used only as the supervised label.
    """
    ordered = sorted(draws, key=lambda item: int(item["draw_no"]))
    prior_actuals: list[list[list[int]]] = []
    output = {"0": [], "1": []}
    for draw in ordered:
        predictions = {
            key: _validate_blocks(draw["predictions"][key], label=f"hypothesis {key}")
            for key in HYPOTHESES
        }
        actual = _validate_blocks(draw["actual"], label="actual result", exact_four=True)
        domain = draw.get("domain")
        if domain is None:
            raise ValueError("Each training draw must provide the full candidate domain for both blocks")
        if len(domain) != 2:
            raise ValueError("domain must contain exactly two blocks")
        for block_index in range(2):
            for number in sorted({int(n) for n in domain[block_index]}):
                output[str(block_index)].append({
                    "draw_no": int(draw["draw_no"]),
                    "features": candidate_features(number, block_index, predictions, prior_actuals),
                    "label": int(number in actual[block_index]),
                    "number": number,
                })
        prior_actuals.append(actual)
    return output


def _fit(samples: Sequence[Mapping]) -> dict | None:
    if len(samples) < 80 or len({int(item["label"]) for item in samples}) < 2:
        return None
    try:
        from sklearn.linear_model import LogisticRegression
        model = LogisticRegression(C=0.5, solver="liblinear", max_iter=500,
                                   class_weight="balanced", random_state=17)
        model.fit([item["features"] for item in samples],
                  [int(item["label"]) for item in samples])
        return {
            "coef": [float(value) for value in model.coef_[0]],
            "intercept": float(model.intercept_[0]),
            "samples": len(samples),
        }
    except (ImportError, ValueError):
        return None


def _probability(features: Sequence[float], fitted: Mapping) -> float:
    from math import exp
    z = float(fitted["intercept"]) + sum(
        float(weight) * float(value)
        for weight, value in zip(fitted["coef"], features)
    )
    if z >= 0:
        return 1.0 / (1.0 + exp(-z))
    e = exp(z)
    return e / (1.0 + e)


def train_walk_forward(draws: Sequence[Mapping], holdout_fraction: float = 0.2) -> dict:
    """Fit separate models per block; score a chronological tail holdout."""
    if not 0.05 <= holdout_fraction <= 0.4:
        raise ValueError("holdout_fraction must be between 0.05 and 0.4")
    ordered = sorted(draws, key=lambda item: int(item["draw_no"]))
    examples = make_examples(ordered)
    models: dict[str, dict | None] = {}
    diagnostics: dict[str, dict] = {}
    for block in ("0", "1"):
        rows = examples[block]
        draw_nos = sorted({int(item["draw_no"]) for item in rows})
        split_index = max(1, min(len(draw_nos) - 1, int(len(draw_nos) * (1 - holdout_fraction)))) if len(draw_nos) > 1 else 0
        split_no = draw_nos[split_index] if draw_nos else None
        train = [item for item in rows if split_no is not None and int(item["draw_no"]) < split_no]
        holdout = [item for item in rows if split_no is not None and int(item["draw_no"]) >= split_no]
        holdout_model = _fit(train)
        scores = []
        if holdout_model:
            for item in holdout:
                p = _probability(item["features"], holdout_model)
                scores.append((p - int(item["label"])) ** 2)
        models[block] = _fit(rows)
        diagnostics[block] = {
            "samples": len(rows),
            "holdout_from": split_no,
            "holdout_samples": len(scores),
            "holdout_brier": sum(scores) / len(scores) if scores else None,
        }
    return {
        "version": MODEL_VERSION,
        "first_no": min((int(d["draw_no"]) for d in ordered), default=None),
        "last_no": max((int(d["draw_no"]) for d in ordered), default=None),
        "draws": len(ordered),
        "models": models,
        "diagnostics": diagnostics,
        "examples": examples,
    }


def predict_next(model: Mapping, hypothesis_predictions: Mapping[str, Sequence[Sequence[int]]],
                 prior_actuals: Sequence[Sequence[Sequence[int]]],
                 domains: Sequence[Sequence[int]]) -> dict:
    """Return exactly four independently selected numbers in each block."""
    if model.get("version") != MODEL_VERSION:
        raise ValueError("Unsupported numeric meta-model version")
    predictions = {
        key: _validate_blocks(hypothesis_predictions[key], label=f"hypothesis {key}")
        for key in HYPOTHESES
    }
    if len(domains) != 2:
        raise ValueError("domains must contain exactly two blocks")
    output: list[list[int]] = []
    probabilities: list[list[dict]] = []
    for block_index, domain in enumerate(domains):
        fitted = model.get("models", {}).get(str(block_index))
        ranked = []
        for number in sorted({int(value) for value in domain}):
            features = candidate_features(number, block_index, predictions, prior_actuals)
            probability = _probability(features, fitted) if fitted else sum(features[:5]) / len(HYPOTHESES)
            ranked.append((probability, number))
        ranked.sort(key=lambda item: (item[0], -item[1]), reverse=True)
        chosen = sorted(number for _, number in ranked[:PICKS_PER_BLOCK])
        if len(chosen) != PICKS_PER_BLOCK:
            raise ValueError(f"Block {block_index + 1} domain has fewer than four candidates")
        output.append(chosen)
        probabilities.append([
            {"number": number, "probability": probability}
            for probability, number in ranked
        ])
    return {
        "draw_no": None,
        "blocks": output,
        "formatted": ",".join(map(str, output[0])) + "|" + ",".join(map(str, output[1])),
        "probabilities": probabilities,
        "trained_through": model.get("last_no"),
    }
