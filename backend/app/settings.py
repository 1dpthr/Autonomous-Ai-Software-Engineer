import os
from pathlib import Path

from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR / ".env")
DATA_DIR = Path(os.getenv("AISE_DATA_DIR", str(BACKEND_DIR / "data"))).resolve()
DATABASE_PATH = DATA_DIR / "aise.sqlite3"
DATASET_DIR = Path(
    os.getenv("AISE_DATASET_DIR", str(BACKEND_DIR / "srs-corpus"))
).resolve()
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
_classifier_model_path = os.getenv("AISE_REQUIREMENT_CLASSIFIER_PATH", "").strip()
REQUIREMENT_CLASSIFIER_PATH = (
    Path(_classifier_model_path).resolve()
    if _classifier_model_path
    else BACKEND_DIR
    / "training-data"
    / "models"
    / "requirement-classifier"
    / "model.json.gz"
)
LOCAL_AGENT_ENABLED = os.getenv("AISE_LOCAL_AGENT_ENABLED", "true").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
LOCAL_LLM_BASE_URL = os.getenv(
    "AISE_LOCAL_LLM_BASE_URL", "http://127.0.0.1:11434"
).rstrip("/")
LOCAL_LLM_MODEL = os.getenv("AISE_LOCAL_LLM_MODEL", "qwen3.5:4b")
LOCAL_LLM_CONTEXT = int(os.getenv("AISE_LOCAL_LLM_CONTEXT", "8192"))
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_DATASET_DOCUMENTS = 50_000
MAX_DATASET_TOTAL_BYTES = 5 * 1024 * 1024 * 1024
