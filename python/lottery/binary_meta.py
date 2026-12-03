"""Walk-forward supervised meta-model for binary hit/miss forecasts.

Training features are generated strictly before each target draw. The target's
actual mask is added only after its feature vector has been recorded.
"""
from __future__ import annotations

from collections import defaultdict
from math import exp, prod
from typing import Callable, Mapping, Sequence

from .binary_analysis import (
    BITS, ROWS, DrawEvent, ModelPrediction, hypothesis_5, hypothesis_7,
    hypothesis_10, hypothesis_12, hypothesis_14, validate_value, _limit_zeros,
)

MODEL_VERSION = 1
CALIBRATION_MODELS = ("10", "12", "7", "5")
BASE_MODELS = ("10", "12", "7", "5", "14")
FEATURE_MODELS = BASE_MODELS


def _feature_predictions(history: Sequence[DrawEvent], target_draw: int,
                         installation: str, calibration: Sequence[Mapping],
                         row: str) -> tuple[list[float], dict[str, ModelPrediction]]:
    prior = [event for event in history if event.draw_no < target_draw]
    predictions = {
        "10": hypothesis_10(prior, row, installation),
        "12": hypothesis_12(prior, row, installation),
        "7": hypothesis_7(prior, row, installation),
        "5": hypothesis_5(prior, row, installation),
    }
    predictions["14"] = hypothesis_14(
        predictions,
        [record for record in calibration
         if record.get("row") == row and record.get("installation") == installation
         and int(record.get("draw_no", 0)) < target_draw],
        row, installation,
    )
    features = [float(p) for key in FEATURE_MODELS for p in predictions[key].bit_probabilities]
    return features, predictions


def _fit_logistic(samples: Sequence[Mapping], bit: int) -> dict | None:
    labels = [int(str(sample["actual"])[bit]) for sample in samples]
    if len(samples) < 40 or len(set(labels)) < 2:
        return None
    try:
        from sklearn.linear_model import LogisticRegression
        x = [sample["features"] for sample in samples]
        model = LogisticRegression(C=0.25, solver="liblinear", max_iter=500, random_state=7)
        model.fit(x, labels)
        return {
            "coef": [float(v) for v in model.coef_[0]],
            "intercept": float(model.intercept_[0]),
            "samples": len(labels),
            "positive": sum(labels),
        }
    except (ImportError, ValueError):
        return None


def train_walk_forward(events: Sequence[DrawEvent], start_no: int = 14689,
                       progress: Callable[[int, int], None] | None = None) -> dict:
    """Generate out-of-sample features chronologically, then fit per-row/per-bit models."""
    ordered = sorted(events, key=lambda event: event.draw_no)
    samples: dict[tuple[str, str], list[dict]] = defaultdict(list)
    calibration: list[dict] = []
    calibration_by_key: dict[tuple[str, str], list[dict]] = defaultdict(list)
    eligible = [event for event in ordered if event.draw_no >= start_no]
    total = len(eligible)
    prior: list[DrawEvent] = []
    cursor = 0
    for index, event in enumerate(eligible):
        while cursor < len(ordered) and ordered[cursor].draw_no < event.draw_no:
            prior.append(ordered[cursor])
            cursor += 1
        for row in ROWS:
            actual = validate_value(event.rows.get(row))
            if actual is None or row in event.restored_rows:
                continue
            features, predictions = _feature_predictions(
                prior, event.draw_no, event.installation,
                calibration_by_key[(row, event.installation)], row
            )
            samples[(row, event.installation)].append({
                "draw_no": event.draw_no,
                "installation": event.installation,
                "features": features,
                "actual": actual,
            })
            calibration_record = {
                "draw_no": event.draw_no,
                "row": row,
                "installation": event.installation,
                "actual": actual,
                "probabilities": {
                    key: list(predictions[key].bit_probabilities) for key in CALIBRATION_MODELS
                },
            }
            calibration.append(calibration_record)
            calibration_by_key[(row, event.installation)].append(calibration_record)
        if progress and (index == total - 1 or (index + 1) % 10 == 0):
            progress(index + 1, total)

    fitted = {}
    installations = sorted({event.installation for event in eligible})
    for row in ROWS:
        fitted[row] = {}
        for installation in installations:
            row_samples = samples.get((row, installation), [])
            per_bit = {str(bit): _fit_logistic(row_samples, bit) for bit in range(BITS)}
            fitted[row][installation] = {
                "samples": len(row_samples),
                "models": per_bit,
                # Keep compact causal examples for the nearest-history fallback.
                "examples": row_samples[-5000:],
            }
    return {
        "version": MODEL_VERSION,
        "start_no": start_no,
        "first_no": eligible[0].draw_no if eligible else None,
        "last_no": eligible[-1].draw_no if eligible else None,
        "draws": total,
        "restored_cells": sum(len(event.restored_rows) for event in eligible),
        "unresolved_cells": sum(
            validate_value(event.rows.get(row)) is None
            for event in eligible for row in ROWS
        ),
        "rows": fitted,
        "calibration": calibration[-5000:],
    }



def update_walk_forward(existing_model: Mapping, events: Sequence[DrawEvent],
                        progress: Callable[[int, int], None] | None = None) -> dict:
    """Append only unseen draws to a trained model, preserving causal ordering.

    Existing examples and calibration records are reused. New features for draw N
    are generated only from events with draw_no < N; restored masks are never
    admitted as target labels. Logistic models are refit on the retained recent
    examples after the new observations have been appended.
    """
    if existing_model.get("version") != MODEL_VERSION:
        raise ValueError("Unsupported or missing meta-model version")
    last_no = existing_model.get("last_no")
    if not isinstance(last_no, int):
        raise ValueError("The saved meta-model has no valid last_no checkpoint")

    ordered = sorted(events, key=lambda event: event.draw_no)
    new_events = [event for event in ordered if event.draw_no > last_no]
    if not new_events:
        raise ValueError(f"No new draws after model checkpoint №{last_no}")

    # JSON-compatible model payload: copy before mutation so callers retain the
    # original checkpoint if training fails partway through.
    import copy
    model = copy.deepcopy(dict(existing_model))
    rows_model = model.setdefault("rows", {})
    samples: dict[tuple[str, str], list[dict]] = defaultdict(list)
    sample_counts: dict[tuple[str, str], int] = defaultdict(int)
    for row, installations in rows_model.items():
        for installation, item in installations.items():
            key = (row, installation)
            samples[key] = list(item.get("examples") or [])
            sample_counts[key] = int(item.get("samples", len(samples[key])))

    calibration = list(model.get("calibration") or [])
    calibration_by_key: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for record in calibration:
        key = (str(record.get("row")), str(record.get("installation")))
        calibration_by_key[key].append(record)

    prior = [event for event in ordered if event.draw_no <= last_no]
    cursor = len(prior)
    total = len(new_events)
    for index, event in enumerate(new_events):
        while cursor < len(ordered) and ordered[cursor].draw_no < event.draw_no:
            prior.append(ordered[cursor])
            cursor += 1
        for row in ROWS:
            actual = validate_value(event.rows.get(row))
            if actual is None or row in event.restored_rows:
                continue
            key = (row, event.installation)
            features, predictions = _feature_predictions(
                prior, event.draw_no, event.installation,
                calibration_by_key[key], row
            )
            sample = {
                "draw_no": event.draw_no,
                "installation": event.installation,
                "features": features,
                "actual": actual,
            }
            samples[key].append(sample)
            sample_counts[key] += 1
            record = {
                "draw_no": event.draw_no,
                "row": row,
                "installation": event.installation,
                "actual": actual,
                "probabilities": {
                    key_name: list(predictions[key_name].bit_probabilities)
                    for key_name in CALIBRATION_MODELS
                },
            }
            calibration.append(record)
            calibration_by_key[key].append(record)

        # The current event becomes available only after every row's features
        # and labels for this draw have been recorded.
        prior.append(event)
        if cursor < len(ordered) and ordered[cursor].draw_no == event.draw_no:
            cursor += 1
        if progress and (index == total - 1 or (index + 1) % 10 == 0):
            progress(index + 1, total)

    installations = sorted({
        event.installation for event in ordered
        if event.draw_no >= int(model.get("start_no", 1))
    })
    for row in ROWS:
        row_models = rows_model.setdefault(row, {})
        for installation in installations:
            key = (row, installation)
            if sample_counts[key] == 0 and not samples[key]:
                continue
            row_samples = samples[key][-5000:]
            row_models[installation] = {
                "samples": sample_counts[key],
                "models": {
                    str(bit): _fit_logistic(row_samples, bit)
                    for bit in range(BITS)
                },
                "examples": row_samples,
            }

    model.update({
        "last_no": new_events[-1].draw_no,
        "draws": int(model.get("draws", 0)) + len(new_events),
        "restored_cells": int(model.get("restored_cells", 0)) +
                          sum(len(event.restored_rows) for event in new_events),
        "unresolved_cells": int(model.get("unresolved_cells", 0)) +
                            sum(validate_value(event.rows.get(row)) is None
                                for event in new_events for row in ROWS),
        "rows": rows_model,
        "calibration": calibration[-5000:],
        "update_count": int(model.get("update_count", 0)) + 1,
    })
    return model



def build_diagnostics(model: Mapping, holdout_fraction: float = 0.2) -> dict:
    """Summarize calibration and coefficients without scoring on training targets.

    Meta-model Brier scores use a chronological tail holdout: models are fitted
    on the earlier stored examples and evaluated only on later examples.
    Base-hypothesis Brier scores use their already walk-forward predictions.
    """
    if model.get("version") != MODEL_VERSION:
        raise ValueError("Unsupported or missing meta-model version")
    if not 0.05 <= holdout_fraction <= 0.4:
        raise ValueError("holdout_fraction must be between 0.05 and 0.4")

    calibration_by_key: dict[tuple[str, str], list[Mapping]] = defaultdict(list)
    for record in model.get("calibration") or []:
        calibration_by_key[(str(record.get("row")), str(record.get("installation")))].append(record)

    rows_result: dict[str, dict] = {}
    all_meta_scores: list[float] = []
    all_base_scores: dict[str, list[float]] = defaultdict(list)
    for row, installations in (model.get("rows") or {}).items():
        rows_result[row] = {}
        for installation, item in installations.items():
            examples = sorted(item.get("examples") or [], key=lambda sample: int(sample.get("draw_no", 0)))
            split = int(len(examples) * (1.0 - holdout_fraction))
            train_samples, test_samples = examples[:split], examples[split:]
            bit_results = []
            for bit in range(BITS):
                fitted = _fit_logistic(train_samples, bit) if len(train_samples) >= 40 else None
                scores = []
                if fitted and test_samples:
                    for sample in test_samples:
                        features = sample.get("features") or []
                        if len(features) != len(fitted["coef"]):
                            continue
                        probability = _sigmoid(
                            float(fitted["intercept"]) +
                            sum(float(weight) * float(value)
                                for weight, value in zip(fitted["coef"], features))
                        )
                        actual = int(str(sample["actual"])[bit])
                        scores.append({
                            "brier": (probability - actual) ** 2,
                            "correct": int((probability >= 0.5) == bool(actual)),
                            "actual": actual,
                        })
                brier = sum(score["brier"] for score in scores) / len(scores) if scores else None
                accuracy = sum(score["correct"] for score in scores) / len(scores) if scores else None
                if brier is not None:
                    all_meta_scores.extend(score["brier"] for score in scores)
                bit_results.append({
                    "bit": bit + 1,
                    "trained": item.get("models", {}).get(str(bit)) is not None,
                    "samples": len(examples),
                    "holdout_samples": len(scores),
                    "holdout_brier": brier,
                    "holdout_accuracy": accuracy,
                    "positive_rate": (
                        sum(int(str(sample["actual"])[bit]) for sample in examples) / len(examples)
                        if examples else None
                    ),
                    "coefficient": (item.get("models", {}).get(str(bit)) or {}).get("coef"),
                    "intercept": (item.get("models", {}).get(str(bit)) or {}).get("intercept"),
                })

            base_result = {}
            records = sorted(calibration_by_key[(row, installation)],
                             key=lambda record: int(record.get("draw_no", 0)))
            for method in CALIBRATION_MODELS:
                per_bit = []
                method_scores = []
                for bit in range(BITS):
                    squared = []
                    for record in records:
                        probs = (record.get("probabilities") or {}).get(method) or []
                        actual = validate_value(record.get("actual"))
                        if len(probs) != BITS or actual is None:
                            continue
                        squared.append((float(probs[bit]) - int(actual[bit])) ** 2)
                    value = sum(squared) / len(squared) if squared else None
                    per_bit.append({"bit": bit + 1, "brier": value, "samples": len(squared)})
                    if value is not None:
                        method_scores.extend(squared)
                base_result[method] = {
                    "samples": len(records),
                    "brier": sum(method_scores) / len(method_scores) if method_scores else None,
                    "per_bit": per_bit,
                }
                all_base_scores[method].extend(method_scores)

            rows_result[row][installation] = {
                "samples": len(examples),
                "holdout_from": (test_samples[0].get("draw_no") if test_samples else None),
                "holdout_to": (test_samples[-1].get("draw_no") if test_samples else None),
                "meta_brier": (
                    sum(score["brier"] for bit in bit_results
                        for score in []) if False else
                    (sum(
                        (float((bit.get("holdout_brier") or 0)) * int(bit.get("holdout_samples") or 0))
                        for bit in bit_results
                    ) / sum(int(bit.get("holdout_samples") or 0) for bit in bit_results)
                     if any(bit.get("holdout_brier") is not None for bit in bit_results) else None)
                ),
                "meta_bits": bit_results,
                "base_models": base_result,
            }

    return {
        "version": MODEL_VERSION,
        "trained_from": model.get("start_no"),
        "trained_through": model.get("last_no"),
        "draws": model.get("draws", 0),
        "holdout_fraction": holdout_fraction,
        "meta_brier": sum(all_meta_scores) / len(all_meta_scores) if all_meta_scores else None,
        "base_brier": {
            method: (sum(scores) / len(scores) if scores else None)
            for method, scores in all_base_scores.items()
        },
        "rows": rows_result,
    }


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = exp(-value)
        return 1.0 / (1.0 + z)
    z = exp(value)
    return z / (1.0 + z)


def _nearest_fallback(features: Sequence[float], examples: Sequence[Mapping]) -> tuple[str, list[float], dict]:
    current = [int(value >= 0.5) for value in features]
    ranked = []
    for sample in examples:
        vector = sample.get("features") or []
        if len(vector) != len(current):
            continue
        distance = sum(a != int(value >= 0.5) for a, value in zip(current, vector))
        ranked.append((distance, int(sample.get("draw_no", 0)), str(sample["actual"])))
    if not ranked:
        return "00000000", [0.5] * BITS, {"fallback": True, "reason": "no training examples"}
    min_distance = min(item[0] for item in ranked)
    nearest = sorted((item for item in ranked if item[0] == min_distance),
                     key=lambda item: item[1], reverse=True)[:30]
    probabilities = [
        sum(int(item[2][bit]) for item in nearest) / len(nearest)
        for bit in range(BITS)
    ]
    bits = "".join("1" if p >= 0.5 else "0" for p in probabilities)
    return bits, probabilities, {
        "fallback": True, "reason": "nearest historical situations",
        "hamming_distance": min_distance, "support": len(nearest),
        "nearest_draws": [item[1] for item in nearest[:10]],
    }


def predict_meta(history: Sequence[DrawEvent], target_draw: int, installation: str,
                 model: Mapping, row_names: Sequence[str] = ROWS) -> dict:
    """Predict target masks using a previously trained, strictly historical model."""
    if model.get("version") != MODEL_VERSION:
        raise ValueError("Unsupported or missing meta-model version")
    raw_meta: dict[str, ModelPrediction] = {}
    raw_base: dict[str, dict[str, ModelPrediction]] = {key: {} for key in BASE_MODELS}
    for row in row_names:
        features, base = _feature_predictions(
            history, target_draw, installation, model.get("calibration") or [], row
        )
        for key in BASE_MODELS:
            raw_base[key][row] = base[key]
        row_model = ((model.get("rows") or {}).get(row) or {}).get(installation) or {}
        per_bit = row_model.get("models") or {}
        if all(per_bit.get(str(bit)) for bit in range(BITS)):
            probs = []
            for bit in range(BITS):
                fitted = per_bit[str(bit)]
                score = float(fitted["intercept"]) + sum(
                    float(weight) * value for weight, value in zip(fitted["coef"], features)
                )
                probs.append(_sigmoid(score))
            bits = "".join("1" if p >= 0.5 else "0" for p in probs)
            diagnostics = {"fallback": False, "training_samples": row_model.get("samples", 0)}
        else:
            bits, probs, diagnostics = _nearest_fallback(
                features, row_model.get("examples") or []
            )
        raw_meta[row] = ModelPrediction(
            bits, probs, prod(1.0 - float(p) for p in probs), diagnostics
        )

    final_meta = {
        row: ModelPrediction(pred.bits, list(pred.bit_probabilities),
                             pred.zero_probability, dict(pred.diagnostics))
        for row, pred in raw_meta.items()
    }
    meta_limiter = _limit_zeros(final_meta)
    base_final = {}
    base_limiters = {}
    for key, predictions in raw_base.items():
        clones = {
            row: ModelPrediction(pred.bits, list(pred.bit_probabilities),
                                 pred.zero_probability, dict(pred.diagnostics))
            for row, pred in predictions.items()
        }
        base_limiters[key] = _limit_zeros(clones)
        base_final[key] = clones

    output = {}
    for row in row_names:
        raw = raw_meta[row]
        final = final_meta[row]
        output[row] = {
            "raw_bits": raw.bits,
            "bits": final.bits,
            "formatted": final.bits[:4] + "/" + final.bits[4:],
            "bit_probabilities": final.bit_probabilities,
            "diagnostics": {**final.diagnostics,
                            "zero_limiter_applied": final.bits != raw.bits},
            "base_predictions": {
                key: {
                    "raw_bits": raw_base[key][row].bits,
                    "bits": base_final[key][row].bits,
                    "formatted": (base_final[key][row].bits[:4] + "/" +
                                  base_final[key][row].bits[4:]),
                    "probabilities": base_final[key][row].bit_probabilities,
                    "diagnostics": {**base_final[key][row].diagnostics,
                                    "zero_limiter_applied":
                                        base_final[key][row].bits != raw_base[key][row].bits},
                }
                for key in BASE_MODELS
            },
        }
    return {
        "draw_no": target_draw,
        "installation": installation,
        "model_version": MODEL_VERSION,
        "rows": output,
        "zero_limiter": {"meta": meta_limiter, "hypotheses": base_limiters},
    }
