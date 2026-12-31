from datetime import datetime, timezone
from pathlib import Path

from . import store
from .settings import (
    BACKEND_DIR,
    DATASET_DIR,
    MAX_DATASET_DOCUMENTS,
    MAX_DATASET_TOTAL_BYTES,
    MAX_UPLOAD_BYTES,
)
from .srs import SUPPORTED_EXTENSIONS, read_srs


def _supported_files(root: Path) -> list[Path]:
    root.mkdir(parents=True, exist_ok=True)
    resolved_root = root.resolve()
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        try:
            path.resolve().relative_to(resolved_root)
        except ValueError:
            continue
        files.append(path)
    return sorted(files)


def index_corpus() -> dict[str, object]:
    files = _supported_files(DATASET_DIR)
    if not files:
        raise ValueError(
            "No SRS documents found. Add .txt, .md, .pdf, or .docx files to "
            "the configured corpus folder, then index again."
        )
    if len(files) > MAX_DATASET_DOCUMENTS:
        raise ValueError(
            f"The corpus contains more than {MAX_DATASET_DOCUMENTS} supported files."
        )

    skipped: list[str] = []
    skipped_count = 0
    total_bytes = 0

    def documents():
        nonlocal total_bytes, skipped_count
        for path in files:
            relative = path.relative_to(DATASET_DIR).as_posix()
            try:
                size = path.stat().st_size
            except OSError as error:
                skipped_count += 1
                if len(skipped) < 20:
                    skipped.append(f"{relative}: {str(error)[:180]}")
                continue
            if size > MAX_UPLOAD_BYTES:
                skipped_count += 1
                if len(skipped) < 20:
                    skipped.append(f"{relative}: exceeds the 10 MiB per-document limit.")
                continue
            if total_bytes + size > MAX_DATASET_TOTAL_BYTES:
                raise ValueError("The corpus exceeds the 5 GiB indexing limit.")
            total_bytes += size
            try:
                text = read_srs(relative, path.read_bytes())
            except (OSError, ValueError) as error:
                skipped_count += 1
                if len(skipped) < 20:
                    skipped.append(f"{relative}: {str(error)[:180]}")
                continue
            yield relative, text

    indexed = store.replace_corpus(documents())
    return {
        "document_count": indexed,
        "skipped_count": skipped_count,
        "error_details": skipped,
        "indexed_at": datetime.now(timezone.utc).isoformat(),
        "directory": (
            DATASET_DIR.relative_to(BACKEND_DIR).as_posix()
            if DATASET_DIR.is_relative_to(BACKEND_DIR)
            else "custom configured directory"
        ),
    }
