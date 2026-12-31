from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.requirement_classifier import probabilities_for
from train_requirement_classifier import fit_classifier, score_metrics, select_threshold


DATA_ROOT = BACKEND_DIR / "training-data" / "raw"
DEFAULT_OUTPUT_DIR = (
    BACKEND_DIR / "training-data" / "models" / "requirement-task-classifiers"
)


def canonical_text(text: str) -> str:
    return " ".join(text.casefold().split())


def read_workbook_rows(path: Path, sheet_name: str | None = None) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Dataset not found: {path}")
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook[sheet_name] if sheet_name else workbook.active
        rows = worksheet.iter_rows(values_only=True)
        headers = next(rows, None)
        if headers is None:
            raise ValueError(f"Dataset sheet is empty: {path}")
        names = [str(value).strip() if value is not None else "" for value in headers]
        return [
            {name: row[index] if index < len(row) else None for index, name in enumerate(names) if name}
            for row in rows
        ]
    finally:
        workbook.close()


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"Dataset not found: {path}")
    with path.open(encoding="utf-8-sig", newline="") as dataset_file:
        return list(csv.DictReader(dataset_file))


def append_labeled_rows(
    examples: list[tuple[str, str, str]],
    source_counts: Counter[str],
    rows: list[dict[str, Any]],
    *,
    source: str,
    text_column: str,
    label_column: str,
    label_map: dict[str, str],
) -> None:
    for row in rows:
        text = str(row.get(text_column) or "").strip()
        raw_label = str(row.get(label_column) or "").strip()
        label = label_map.get(raw_label.casefold())
        if not text or not label:
            continue
        examples.append((text, label, source))
        source_counts[source] += 1


def load_fr_nfr_examples() -> tuple[list[tuple[str, str, str]], Counter[str]]:
    examples: list[tuple[str, str, str]] = []
    source_counts: Counter[str] = Counter()

    append_labeled_rows(
        examples,
        source_counts,
        read_workbook_rows(DATA_ROOT / "mendeley-6118" / "FR_NFR_Dataset.xlsx"),
        source="mendeley-fr-nfr-6118",
        text_column="Requirement Text",
        label_column="Type",
        label_map={"fr": "FR", "nfr": "NFR"},
    )
    append_labeled_rows(
        examples,
        source_counts,
        read_csv_rows(DATA_ROOT / "mendeley-8854" / "requirements_preprocessed.csv"),
        source="mendeley-unified-direct-fr-nfr",
        text_column="Requirement Text (Original Requirement)",
        label_column="Class",
        label_map={"fr": "FR", "nfr": "NFR"},
    )
    append_labeled_rows(
        examples,
        source_counts,
        read_workbook_rows(
            DATA_ROOT
            / "mendeley-1145"
            / "Cornelius_FR_NFR_Curated_Mendeley_Dataset_2025.xlsx",
            sheet_name="Complete_Dataset",
        ),
        source="mendeley-fr-nfr-1145",
        text_column="Description",
        label_column="Requirement_Type",
        label_map={"functional": "FR", "non-functional": "NFR"},
    )
    append_labeled_rows(
        examples,
        source_counts,
        read_workbook_rows(
            DATA_ROOT / "zenodo-15082900" / "dcai24_src_dataset.xlsx"
        ),
        source="zenodo-fr-nfr-15082900",
        text_column="Requirement",
        label_column="Type",
        label_map={"fr": "FR", "nfr": "NFR"},
    )
    gitreq_rows = read_csv_rows(DATA_ROOT / "gitreq" / "GitReq.csv")
    append_labeled_rows(
        examples,
        source_counts,
        gitreq_rows,
        source="gitreq-binary",
        text_column="RequirementText",
        label_column="class_label",
        label_map={
            "functional": "FR",
            "security": "NFR",
            "performance": "NFR",
            "portability": "NFR",
            "availability": "NFR",
            "fault-tolerance": "NFR",
            "scalability": "NFR",
            "maintainability": "NFR",
        },
    )
    return examples, source_counts


def load_gitreq_quality_examples() -> tuple[list[tuple[str, str, str]], Counter[str]]:
    examples: list[tuple[str, str, str]] = []
    source_counts: Counter[str] = Counter()
    append_labeled_rows(
        examples,
        source_counts,
        read_csv_rows(DATA_ROOT / "gitreq" / "GitReq.csv"),
        source="gitreq-quality-6302",
        text_column="RequirementText",
        label_column="class_label",
        label_map={
            "functional": "Functional",
            "security": "Security",
            "performance": "Performance",
            "portability": "Portability",
            "availability": "Availability",
            "fault-tolerance": "Fault-tolerance",
            "scalability": "Scalability",
            "maintainability": "Maintainability",
        },
    )
    return examples, source_counts


def prepare_splits(
    examples: list[tuple[str, str, str]],
) -> tuple[dict[str, list[tuple[str, str]]], dict[str, int]]:
    labels_by_text: dict[str, set[str]] = defaultdict(set)
    text_by_key: dict[str, str] = {}
    for text, label, _ in examples:
        key = canonical_text(text)
        if key:
            labels_by_text[key].add(label)
            text_by_key.setdefault(key, text)

    conflicts = sum(len(labels) > 1 for labels in labels_by_text.values())
    unique = [
        (text_by_key[key], next(iter(labels)))
        for key, labels in labels_by_text.items()
        if len(labels) == 1
    ]
    by_label: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for text, label in unique:
        by_label[label].append((text, label))

    splits: dict[str, list[tuple[str, str]]] = {
        "train": [],
        "validation": [],
        "test": [],
    }
    for label, rows in by_label.items():
        rows.sort(
            key=lambda row: hashlib.sha256(
                canonical_text(row[0]).encode("utf-8")
            ).hexdigest()
        )
        if len(rows) < 3:
            splits["train"].extend(rows)
            continue
        validation_count = max(1, len(rows) // 10)
        test_count = max(1, len(rows) // 10)
        if validation_count + test_count >= len(rows):
            validation_count = test_count = 1
        splits["validation"].extend(rows[:validation_count])
        splits["test"].extend(rows[validation_count : validation_count + test_count])
        splits["train"].extend(rows[validation_count + test_count :])

    return splits, {
        "raw_labeled_rows": len(examples),
        "unique_texts": len(labels_by_text),
        "deduplicated_rows": len(unique),
        "conflicting_texts_excluded": conflicts,
    }


def train_one(
    name: str,
    task: str,
    examples: list[tuple[str, str, str]],
    source_counts: Counter[str],
    output_dir: Path,
    label_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    splits, data_counts = prepare_splits(examples)
    train_rows = splits["train"]
    validation_rows = splits["validation"]
    test_rows = splits["test"]
    if not train_rows or not validation_rows or not test_rows:
        raise ValueError(f"Insufficient labeled examples to split {name}.")

    texts = [row[0] for row in train_rows]
    labels_by_row = [[row[1]] for row in train_rows]
    model, labels = fit_classifier(texts, labels_by_row)
    validation_expected = [{row[1]} for row in validation_rows]
    test_expected = [{row[1]} for row in test_rows]
    validation_probabilities = [
        probabilities_for(row[0], model) for row in validation_rows
    ]
    test_probabilities = [probabilities_for(row[0], model) for row in test_rows]
    threshold, validation_micro_f1 = select_threshold(
        validation_expected, validation_probabilities, labels
    )
    model["decision_threshold"] = threshold
    model["label_names"] = {
        label: (label_names or {}).get(label, label) for label in labels
    }
    model["task"] = task
    model["training_sources"] = sorted(source_counts)
    metrics: dict[str, Any] = {
        "name": name,
        "task": task,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "training_method": "hashed unigram/bigram one-vs-rest multinomial Naive Bayes",
        "source_counts": dict(sorted(source_counts.items())),
        "data_counts": {
            **data_counts,
            "train": len(train_rows),
            "validation": len(validation_rows),
            "test": len(test_rows),
            "labels": len(labels),
        },
        "model": {
            "decision_threshold": threshold,
            "validation_micro_f1_at_threshold": validation_micro_f1,
        },
        "test_metrics": score_metrics(
            test_expected, test_probabilities, labels, threshold
        ),
        "scope": (
            "Requirement classification only. This model does not generate "
            "application code or complete projects."
        ),
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(output_dir / "model.json.gz", "wt", encoding="utf-8") as model_file:
        json.dump(model, model_file, separators=(",", ":"), ensure_ascii=False)
    (output_dir / "metrics.json").write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train separate classifiers for compatible sourced requirement tasks."
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()

    jobs = [
        (
            "functional-vs-nonfunctional",
            "binary FR/NFR classification",
            load_fr_nfr_examples(),
            {"FR": "Functional requirement", "NFR": "Non-functional requirement"},
        ),
        (
            "gitreq-quality",
            "GitReq requirement quality-category classification",
            load_gitreq_quality_examples(),
            {
                "Functional": "Functional",
                "Security": "Security",
                "Performance": "Performance",
                "Portability": "Portability",
                "Availability": "Availability",
                "Fault-tolerance": "Fault-tolerance",
                "Scalability": "Scalability",
                "Maintainability": "Maintainability",
            },
        ),
    ]
    results = []
    for directory, task, (examples, source_counts), label_names in jobs:
        results.append(
            train_one(
                directory,
                task,
                examples,
                source_counts,
                args.output_dir / directory,
                label_names,
            )
        )
    print(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
