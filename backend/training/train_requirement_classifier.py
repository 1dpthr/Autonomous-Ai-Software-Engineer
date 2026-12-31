from __future__ import annotations

import argparse
import ast
import csv
import gzip
import json
import math
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.requirement_classifier import (
    FEATURE_BUCKETS,
    load_classifier_model,
    predict_requirement,
    probabilities_for,
    text_features,
)


DATA_ROOT = (
    BACKEND_DIR
    / "training-data"
    / "raw"
    / "mendeley-14739"
    / "extracted"
    / "Requirement_Classification-main"
    / "data"
)
DEFAULT_OUTPUT_DIR = (
    BACKEND_DIR / "training-data" / "models" / "requirement-classifier"
)
LABEL_PATTERN = re.compile(r"\d+(?:\.\d+){0,2}")
SOURCE_DOI = "10.17632/2k7fkxxwbt.1"
SMOOTHING = 1.0


def parse_labels(value: Any) -> list[str]:
    if isinstance(value, (list, tuple, set)):
        candidates = value
    elif value is None:
        return []
    else:
        raw = str(value).strip()
        if not raw:
            return []
        try:
            parsed = ast.literal_eval(raw)
        except (SyntaxError, ValueError):
            parsed = raw.split(",")
        candidates = parsed if isinstance(parsed, (list, tuple, set)) else [parsed]

    labels = {
        str(candidate).strip()
        for candidate in candidates
        if candidate is not None and LABEL_PATTERN.fullmatch(str(candidate).strip())
    }
    return sorted(labels)


def read_examples(path: Path) -> tuple[list[str], list[list[str]]]:
    if not path.is_file():
        raise FileNotFoundError(f"Dataset split not found: {path}")

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook.active.iter_rows(values_only=True)
        headers = next(rows, None)
        if headers is None:
            raise ValueError(f"Dataset split is empty: {path}")
        columns = {str(name): index for index, name in enumerate(headers) if name}

        text_column = columns.get("requirement_text")
        label_column = columns.get("valid_labels", columns.get("leaf_labels"))
        if text_column is None or label_column is None:
            raise ValueError(
                f"{path} must contain requirement_text and valid_labels or leaf_labels."
            )

        texts: list[str] = []
        labels: list[list[str]] = []
        for row in rows:
            text = str(row[text_column] or "").strip()
            row_labels = parse_labels(row[label_column])
            if text and row_labels:
                texts.append(text)
                labels.append(row_labels)
        if not texts:
            raise ValueError(f"No labeled requirement rows found in {path}")
        return texts, labels
    finally:
        workbook.close()


def count_workbook_records(path: Path) -> int | None:
    if not path.is_file():
        return None
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        return max(workbook.active.max_row - 1, 0)
    finally:
        workbook.close()


def read_label_names(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8-sig", newline="") as taxonomy_file:
        return {
            row["node_id"]: row["name"]
            for row in csv.DictReader(taxonomy_file)
            if row.get("node_id") and row.get("name")
        }


def fit_classifier(
    texts: list[str], label_sets: list[list[str]]
) -> tuple[dict[str, Any], list[str]]:
    labels = sorted({label for example_labels in label_sets for label in example_labels})
    positive_documents: Counter[str] = Counter()
    positive_features = {label: Counter() for label in labels}
    total_features: Counter[int] = Counter()

    for text, example_labels in zip(texts, label_sets):
        features = text_features(text)
        total_features.update(features)
        for label in example_labels:
            positive_documents[label] += 1
            positive_features[label].update(features)

    total_documents = len(texts)
    total_tokens = sum(total_features.values())
    priors: dict[str, float] = {}
    likelihood_ratios: dict[str, dict[str, float]] = {}
    for label in labels:
        positive_count = positive_documents[label]
        negative_count = total_documents - positive_count
        positive_token_count = sum(positive_features[label].values())
        negative_token_count = total_tokens - positive_token_count
        priors[label] = math.log(
            (positive_count + SMOOTHING) / (negative_count + SMOOTHING)
        )
        weights: dict[str, float] = {}
        for bucket, total_count in total_features.items():
            positive_feature_count = positive_features[label][bucket]
            negative_feature_count = total_count - positive_feature_count
            weight = math.log(
                (positive_feature_count + SMOOTHING)
                / (positive_token_count + SMOOTHING * FEATURE_BUCKETS)
            ) - math.log(
                (negative_feature_count + SMOOTHING)
                / (negative_token_count + SMOOTHING * FEATURE_BUCKETS)
            )
            if weight:
                weights[str(bucket)] = weight
        likelihood_ratios[label] = weights

    return {
        "labels": labels,
        "feature_buckets": FEATURE_BUCKETS,
        "log_priors": priors,
        "log_likelihood_ratios": likelihood_ratios,
        "smoothing": SMOOTHING,
    }, labels


def score_metrics(
    expected: list[set[str]],
    probabilities: list[list[float]],
    labels: list[str],
    threshold: float,
) -> dict[str, Any]:
    counts = {
        label: {"true_positive": 0, "false_positive": 0, "false_negative": 0}
        for label in labels
    }
    exact_matches = 0
    for actual, row in zip(expected, probabilities):
        predicted = {
            label for label, probability in zip(labels, row) if probability >= threshold
        }
        exact_matches += predicted == actual
        for label in labels:
            if label in actual and label in predicted:
                counts[label]["true_positive"] += 1
            elif label in predicted:
                counts[label]["false_positive"] += 1
            elif label in actual:
                counts[label]["false_negative"] += 1

    total_tp = sum(item["true_positive"] for item in counts.values())
    total_fp = sum(item["false_positive"] for item in counts.values())
    total_fn = sum(item["false_negative"] for item in counts.values())

    def precision_recall_f1(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        return precision, recall, f1

    per_label: dict[str, Any] = {}
    macro_f1 = 0.0
    for label, item in counts.items():
        precision, recall, f1 = precision_recall_f1(
            item["true_positive"], item["false_positive"], item["false_negative"]
        )
        macro_f1 += f1
        per_label[label] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": item["true_positive"] + item["false_negative"],
        }

    micro_precision, micro_recall, micro_f1 = precision_recall_f1(
        total_tp, total_fp, total_fn
    )
    return {
        "micro_precision": micro_precision,
        "micro_recall": micro_recall,
        "micro_f1": micro_f1,
        "macro_f1": macro_f1 / len(labels) if labels else 0.0,
        "subset_accuracy": exact_matches / len(expected) if expected else 0.0,
        "per_label": per_label,
    }


def select_threshold(
    expected: list[set[str]],
    probabilities: list[list[float]],
    labels: list[str],
) -> tuple[float, float]:
    best_threshold = 0.5
    best_score = -1.0
    for threshold in (index / 100 for index in range(10, 91, 5)):
        score = score_metrics(expected, probabilities, labels, threshold)["micro_f1"]
        if (score, -abs(threshold - 0.5)) > (
            best_score,
            -abs(best_threshold - 0.5),
        ):
            best_threshold = threshold
            best_score = score
    return best_threshold, best_score


def train(data_root: Path, output_dir: Path) -> dict[str, Any]:
    split_dir = data_root / "4_splitting" / "data" / "grouped"
    train_texts, train_labels = read_examples(split_dir / "train.xlsx")
    val_texts, val_labels = read_examples(split_dir / "val.xlsx")
    test_texts, test_labels = read_examples(split_dir / "test.xlsx")

    model, labels = fit_classifier(train_texts, train_labels)
    known_labels = set(labels)
    validation_unknown_rows = sum(
        bool(set(row_labels) - known_labels) for row_labels in val_labels
    )
    test_unknown_rows = sum(
        bool(set(row_labels) - known_labels) for row_labels in test_labels
    )
    y_val = [set(row_labels) & known_labels for row_labels in val_labels]
    y_test = [set(row_labels) & known_labels for row_labels in test_labels]
    validation_probabilities = [
        probabilities_for(text, model) for text in val_texts
    ]
    test_probabilities = [probabilities_for(text, model) for text in test_texts]
    threshold, validation_micro_f1 = select_threshold(
        y_val, validation_probabilities, labels
    )
    test_metrics = score_metrics(y_test, test_probabilities, labels, threshold)

    processed_count = count_workbook_records(
        data_root / "3_preprocessing" / "processed_requirements.xlsx"
    )
    label_names = read_label_names(data_root.parent / "taxonomy" / "taxonomy_nodes.csv")
    missing_names = set(labels) - set(label_names)
    if missing_names:
        raise ValueError(f"Taxonomy names are missing labels: {sorted(missing_names)}")
    model["label_names"] = {label: label_names[label] for label in labels}
    split_total = len(train_texts) + len(val_texts) + len(test_texts)
    metrics: dict[str, Any] = {
        "task": "multi-label software requirement taxonomy-category classification",
        "source_doi": SOURCE_DOI,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "counts": {
            "train": len(train_texts),
            "validation": len(val_texts),
            "test": len(test_texts),
            "split_total": split_total,
            "processed_workbook": processed_count,
            "processed_minus_splits": (
                processed_count - split_total if processed_count is not None else None
            ),
            "validation_rows_with_unseen_labels": validation_unknown_rows,
            "test_rows_with_unseen_labels": test_unknown_rows,
            "labels": len(labels),
            "feature_buckets": FEATURE_BUCKETS,
        },
        "model": {
            "classifier": "hashed-feature one-vs-rest multinomial Naive Bayes",
            "features": "word unigrams and bigrams",
            "decision_threshold": threshold,
            "validation_micro_f1_at_threshold": validation_micro_f1,
        },
        "test_metrics": test_metrics,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / "model.json.gz"
    metrics_path = output_dir / "metrics.json"
    model["decision_threshold"] = threshold
    model["source_doi"] = SOURCE_DOI
    with gzip.open(model_path, "wt", encoding="utf-8") as model_file:
        json.dump(model, model_file, separators=(",", ":"), ensure_ascii=False)
    metrics_path.write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "model_path": str(model_path),
                "metrics_path": str(metrics_path),
                "counts": metrics["counts"],
                "threshold": threshold,
                "test_metrics": {
                    key: value
                    for key, value in test_metrics.items()
                    if key != "per_label"
                },
            },
            indent=2,
        )
    )
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train and evaluate a CPU-friendly requirement classifier."
    )
    parser.add_argument("--data-root", type=Path, default=DATA_ROOT)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--predict-text", help="Classify one requirement using a saved model.")
    parser.add_argument(
        "--model-path",
        type=Path,
        default=DEFAULT_OUTPUT_DIR / "model.json.gz",
        help="Path to the saved gzip-compressed JSON model.",
    )
    arguments = parser.parse_args()
    if arguments.predict_text is not None:
        model = load_classifier_model(arguments.model_path)
        print(
            json.dumps(
                predict_requirement(arguments.predict_text, model),
                indent=2,
                ensure_ascii=False,
            )
        )
        return
    train(arguments.data_root, arguments.output_dir)


if __name__ == "__main__":
    main()
