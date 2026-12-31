import gzip
import hashlib
import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .settings import REQUIREMENT_CLASSIFIER_PATH


FEATURE_BUCKETS = 16_384
TOKEN_PATTERN = re.compile(r"\b\w+\b", re.UNICODE)


@lru_cache(maxsize=3)
def load_classifier_model(
    path: Path = REQUIREMENT_CLASSIFIER_PATH,
) -> dict[str, Any]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as model_file:
            model = json.load(model_file)
    except (OSError, EOFError, json.JSONDecodeError) as error:
        raise RuntimeError(
            f"Could not load requirement classifier model at {path}: {error}"
        ) from error
    if (
        not isinstance(model, dict)
        or model.get("feature_buckets") != FEATURE_BUCKETS
        or not isinstance(model.get("labels"), list)
        or not isinstance(model.get("log_priors"), dict)
        or not isinstance(model.get("log_likelihood_ratios"), dict)
        or not isinstance(model.get("label_names"), dict)
        or not isinstance(model.get("decision_threshold"), (int, float))
    ):
        raise RuntimeError(f"Invalid requirement classifier model: {path}")
    return model


@lru_cache(maxsize=200_000)
def feature_bucket(feature: str) -> int:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") % FEATURE_BUCKETS


def text_features(text: str) -> dict[int, int]:
    tokens = TOKEN_PATTERN.findall(text.lower())
    features: dict[int, int] = {}
    for token in tokens:
        bucket = feature_bucket(token)
        features[bucket] = features.get(bucket, 0) + 1
    for left, right in zip(tokens, tokens[1:]):
        bucket = feature_bucket(f"{left}\x1f{right}")
        features[bucket] = features.get(bucket, 0) + 1
    return features


def probabilities_for(text: str, model: dict[str, Any]) -> list[float]:
    features = text_features(text)
    probabilities = []
    for label in model["labels"]:
        score = model["log_priors"][label]
        weights = model["log_likelihood_ratios"][label]
        score += sum(
            count * weights.get(str(bucket), 0.0)
            for bucket, count in features.items()
        )
        score = max(-60.0, min(60.0, score))
        probabilities.append(1.0 / (1.0 + math.exp(-score)))
    return probabilities


def predict_requirement(text: str, model: dict[str, Any]) -> list[dict[str, Any]]:
    probabilities = probabilities_for(text, model)
    threshold = float(model["decision_threshold"])
    predictions = [
        {
            "code": code,
            "name": model["label_names"].get(code, code),
            "confidence": round(probability, 4),
        }
        for code, probability in zip(model["labels"], probabilities)
        if probability >= threshold
    ]
    return sorted(predictions, key=lambda item: item["confidence"], reverse=True)


def classify_requirements(
    requirements: list[dict[str, Any]],
    model_path: Path = REQUIREMENT_CLASSIFIER_PATH,
) -> tuple[list[dict[str, Any]], str]:
    if not model_path.is_file():
        return requirements, "model_missing"
    model = load_classifier_model(model_path)
    classified = [
        {
            **requirement,
            "predicted_categories": predict_requirement(requirement["text"], model),
        }
        for requirement in requirements
    ]
    return classified, "ready"


def classifier_status(model_path: Path = REQUIREMENT_CLASSIFIER_PATH) -> str:
    if not model_path.is_file():
        return "model_missing"
    try:
        load_classifier_model(model_path)
    except RuntimeError:
        return "invalid_model"
    return "ready"
