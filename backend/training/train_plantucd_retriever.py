from __future__ import annotations

import argparse
import gzip
import json
import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR / "training-data" / "raw" / "plantucd"
DEFAULT_OUTPUT_DIR = (
    BACKEND_DIR / "training-data" / "models" / "plantucd-retriever"
)
SOURCE_DOI = "10.36227/techrxiv.176772833.35984408/v1"
TOKEN_PATTERN = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)
OUTPUT_TOKEN_PATTERN = re.compile(r"\w+", re.UNICODE)


def canonical_requirement(text: str) -> str:
    return " ".join(text.casefold().split())


def requirement_features(text: str) -> Counter[str]:
    tokens = [token.casefold() for token in TOKEN_PATTERN.findall(text)]
    features = Counter(f"w:{token}" for token in tokens)
    features.update(
        Counter(f"b:{left}\x1f{right}" for left, right in zip(tokens, tokens[1:]))
    )
    return features


def read_jsonl(
    path: Path, *, skip_empty_requirements: bool = False
) -> tuple[list[dict[str, Any]], int]:
    if not path.is_file():
        raise FileNotFoundError(f"Dataset split not found: {path}")
    records: list[dict[str, Any]] = []
    skipped_empty_requirements = 0
    with path.open(encoding="utf-8") as source_file:
        for line_number, line in enumerate(source_file, start=1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON at {path}:{line_number}") from error
            if (
                not isinstance(record, dict)
                or not isinstance(record.get("PlantUML"), str)
                or not record["PlantUML"].strip()
                or not isinstance(record.get("Output_AST"), dict)
            ):
                raise ValueError(f"Invalid requirement/diagram record at {path}:{line_number}")
            if not isinstance(record.get("HumanLang"), str) or not record["HumanLang"].strip():
                if skip_empty_requirements:
                    skipped_empty_requirements += 1
                    continue
                raise ValueError(
                    f"Empty requirement text at {path}:{line_number}; "
                    "only test rows can be explicitly excluded."
                )
            records.append(record)
    if not records:
        raise ValueError(f"Dataset split contains no records: {path}")
    return records, skipped_empty_requirements


def fit_retriever(records: list[dict[str, Any]]) -> dict[str, Any]:
    document_frequencies: Counter[str] = Counter()
    document_features: list[Counter[str]] = []
    for record in records:
        features = requirement_features(record["HumanLang"])
        if not features:
            raise ValueError(
                f"Requirement has no searchable terms: {record['Model']}/"
                f"{record['RequirementIndex']}"
            )
        document_features.append(features)
        document_frequencies.update(features.keys())

    document_count = len(records)
    inverse_document_frequency = {
        feature: math.log((document_count + 1) / (frequency + 1)) + 1.0
        for feature, frequency in document_frequencies.items()
    }
    postings: dict[str, list[list[float | int]]] = defaultdict(list)

    for document_index, features in enumerate(document_features):
        weights = {
            feature: (1.0 + math.log(count)) * inverse_document_frequency[feature]
            for feature, count in features.items()
        }
        norm = math.sqrt(sum(weight * weight for weight in weights.values()))
        for feature, weight in weights.items():
            postings[feature].append([document_index, weight / norm])

    return {
        "version": 1,
        "source_doi": SOURCE_DOI,
        "feature_scheme": "word unigram and bigram TF-IDF cosine similarity",
        "document_count": document_count,
        "inverse_document_frequency": inverse_document_frequency,
        "postings": dict(postings),
        "documents": [
            {
                "requirement": record["HumanLang"],
                "plantuml": record["PlantUML"],
                "model": record["Model"],
                "requirement_index": record["RequirementIndex"],
                "ast": record["Output_AST"],
            }
            for record in records
        ],
    }


def retrieve(
    requirement: str, model: dict[str, Any], top_k: int = 1
) -> list[dict[str, Any]]:
    features = requirement_features(requirement)
    idf = model["inverse_document_frequency"]
    query_weights = {
        feature: (1.0 + math.log(count)) * idf[feature]
        for feature, count in features.items()
        if feature in idf
    }
    query_norm = math.sqrt(sum(weight * weight for weight in query_weights.values()))
    if query_norm == 0:
        raise ValueError("No words in this requirement overlap the trained vocabulary.")
    scores: dict[int, float] = defaultdict(float)
    for feature, weight in query_weights.items():
        normalized_weight = weight / query_norm
        for document_index, document_weight in model["postings"].get(feature, []):
            scores[document_index] += normalized_weight * document_weight

    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]
    return [
        {
            **model["documents"][document_index],
            "similarity": round(score, 6),
        }
        for document_index, score in ranked
    ]


def diagram_tokens(text: str) -> Counter[str]:
    return Counter(token.casefold() for token in OUTPUT_TOKEN_PATTERN.findall(text))


def token_overlap(expected: str, predicted: str) -> tuple[float, float, float]:
    expected_tokens = diagram_tokens(expected)
    predicted_tokens = diagram_tokens(predicted)
    overlap = sum((expected_tokens & predicted_tokens).values())
    precision = overlap / sum(predicted_tokens.values()) if predicted_tokens else 0.0
    recall = overlap / sum(expected_tokens.values()) if expected_tokens else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    return precision, recall, f1


def evaluate(
    model: dict[str, Any], test_records: list[dict[str, Any]], top_k: int = 5
) -> dict[str, Any]:
    exact_top_one = 0
    exact_top_k = 0
    precision_sum = 0.0
    recall_sum = 0.0
    f1_sum = 0.0
    similarity_sum = 0.0
    for record in test_records:
        results = retrieve(record["HumanLang"], model, top_k=top_k)
        top_one = results[0]
        expected = " ".join(record["PlantUML"].split())
        predicted = " ".join(top_one["plantuml"].split())
        exact_top_one += expected == predicted
        exact_top_k += any(
            expected == " ".join(result["plantuml"].split()) for result in results
        )
        precision, recall, f1 = token_overlap(
            record["PlantUML"], top_one["plantuml"]
        )
        precision_sum += precision
        recall_sum += recall
        f1_sum += f1
        similarity_sum += top_one["similarity"]

    count = len(test_records)
    return {
        "examples": count,
        "exact_diagram_match_top_1": exact_top_one / count,
        "exact_diagram_match_top_5": exact_top_k / count,
        "mean_diagram_token_precision_top_1": precision_sum / count,
        "mean_diagram_token_recall_top_1": recall_sum / count,
        "mean_diagram_token_f1_top_1": f1_sum / count,
        "mean_requirement_similarity_top_1": similarity_sum / count,
    }


def train(data_dir: Path, output_dir: Path) -> dict[str, Any]:
    training_records, skipped_training_records = read_jsonl(
        data_dir / "PlantUCD_dataset_train.jsonl"
    )
    test_records, skipped_test_records = read_jsonl(
        data_dir / "PlantUCD_dataset_test.jsonl",
        skip_empty_requirements=True,
    )
    if skipped_training_records:
        raise ValueError("Training split unexpectedly contains empty requirements.")
    test_requirements = {
        canonical_requirement(record["HumanLang"]) for record in test_records
    }
    filtered_records = [
        record
        for record in training_records
        if canonical_requirement(record["HumanLang"]) not in test_requirements
    ]
    filtered_count = len(training_records) - len(filtered_records)
    if not filtered_records:
        raise ValueError("No training examples remain after removing test-text overlap.")

    model = fit_retriever(filtered_records)
    metrics: dict[str, Any] = {
        "name": "PlantUCD requirement-to-diagram retrieval baseline",
        "source_doi": SOURCE_DOI,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "training_method": model["feature_scheme"],
        "train_examples_before_overlap_filter": len(training_records),
        "train_examples_after_overlap_filter": len(filtered_records),
        "removed_train_examples_matching_test_text": filtered_count,
        "test_examples": len(test_records),
        "test_rows_skipped_empty_requirements": skipped_test_records,
        "test_model_ids_overlap_training": len(
            {record["Model"] for record in filtered_records}
            & {record["Model"] for record in test_records}
        ),
        "test_requirement_text_overlap_after_filter": 0,
        "test_metrics": evaluate(model, test_records),
        "scope": (
            "Retrieves a similar PlantUML diagram for one requirement. "
            "It does not generate complete source-code repositories."
        ),
    }
    model["decision_note"] = (
        "Similarity retrieval only. A high score is not a correctness guarantee."
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    model_path = output_dir / "model.json.gz"
    metrics_path = output_dir / "metrics.json"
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
                "train_examples": metrics["train_examples_after_overlap_filter"],
                "removed_overlap_examples": filtered_count,
                "test_examples": len(test_records),
                "test_metrics": metrics["test_metrics"],
            },
            indent=2,
        )
    )
    return metrics


def load_model(path: Path) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as model_file:
        model = json.load(model_file)
    if (
        not isinstance(model, dict)
        or model.get("version") != 1
        or not isinstance(model.get("documents"), list)
        or not isinstance(model.get("postings"), dict)
        or not isinstance(model.get("inverse_document_frequency"), dict)
    ):
        raise ValueError(f"Invalid PlantUCD retrieval model: {path}")
    return model


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train/evaluate a CPU-friendly PlantUCD retrieval baseline."
    )
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--predict-text", help="Retrieve diagrams for one requirement.")
    parser.add_argument(
        "--model-path",
        type=Path,
        default=DEFAULT_OUTPUT_DIR / "model.json.gz",
    )
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k must be at least 1")
    if args.predict_text is not None:
        model = load_model(args.model_path)
        print(
            json.dumps(
                retrieve(args.predict_text, model, top_k=args.top_k),
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    train(args.data_dir, args.output_dir)


if __name__ == "__main__":
    main()
