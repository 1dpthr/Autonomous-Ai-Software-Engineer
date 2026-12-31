# Requirement classifier training

This CPU-friendly training job learns multi-label requirement categories from
the grouped train/validation/test spreadsheets in the Mendeley 14,739-entry
dataset using a hashed-feature Naive Bayes classifier. It is a requirement
classifier, not a fine-tuned code-generating agent.

From the repository root in PowerShell:

```powershell
python -m venv backend\.venv-training
backend\.venv-training\Scripts\python.exe -m pip install -r backend\training\requirements.txt
backend\.venv-training\Scripts\python.exe backend\training\train_requirement_classifier.py
```

The script saves `model.json.gz` and `metrics.json` under
`backend\training-data\models\requirement-classifier`. The dataset and generated
model are ignored by Git; keep the provenance and license review in
`backend\training-data\SOURCES.json` with any use or redistribution.

To classify a requirement with the saved model:

```powershell
backend\.venv-training\Scripts\python.exe backend\training\train_requirement_classifier.py --predict-text "The system shall validate each submitted email address."
```

## PlantUCD diagram retriever

Train a CPU-friendly retrieval baseline on the PlantUCD training split and
evaluate on its held-out test split:

```powershell
backend\.venv-training\Scripts\python.exe backend\training\train_plantucd_retriever.py
backend\.venv-training\Scripts\python.exe backend\training\train_plantucd_retriever.py --predict-text "A customer places an order containing products." --top-k 3
```

Artifacts are saved to
`backend\training-data\models\plantucd-retriever`. The script removes training
rows whose requirement text also occurs in the test split, and reports
retrieval metrics. This is a TF-IDF nearest-neighbor retrieval baseline, not a
fine-tuned language model: it returns a similar PlantUML example for an
individual requirement and cannot generate complete application repositories.
Keep the upstream test split separate from model fitting.

The published dataset record reports 14,739 examples, but the archived
processed workbook has 14,713 rows and its provided grouped splits total
14,700. The script uses only the provided grouped splits and records the
unresolved 13-row discrepancy in its metrics.

## Additional requirement-task classifiers

Train separate CPU-friendly classifiers for compatible sourced labels:

```powershell
backend\.venv-training\Scripts\python.exe backend\training\train_requirement_task_classifiers.py
```

The script saves:

- `functional-vs-nonfunctional`: FR/NFR model trained from compatible rows in
  the Mendeley FR/NFR, GitReq, and Zenodo datasets. Exact duplicate texts are
  collapsed and texts with contradictory labels are excluded.
- `gitreq-quality`: eight-category requirement classifier trained only on
  GitReq. Rare-category results are weak; inspect its per-label metrics before
  using it.

Artifacts and test metrics are written under
`backend\training-data\models\requirement-task-classifiers`. To run a saved
model with the existing prediction CLI, pass its model path:

```powershell
backend\.venv-training\Scripts\python.exe backend\training\train_requirement_classifier.py --model-path backend\training-data\models\requirement-task-classifiers\functional-vs-nonfunctional\model.json.gz --predict-text "The system shall validate each submitted email address."
```

`backend\training-data\SOURCES.json` records per-source licenses, verified
counts, overlap, exclusions, and all training metrics. Its 50k-plus total is a
count of text-bearing source records across separate tasks, not 50k unique
requirements or examples fitted by one model. Exact normalized texts total
35,300, with substantial overlap between datasets. The Git-ignored training
data includes held-out examples; each trainer keeps its own test split out of
fitting.

These are classifiers and a diagram retriever, not a trained full-stack code
generator. The available requirement datasets do not provide 50,000
license-clear, verified SRS-to-frontend/backend/test pairs.
