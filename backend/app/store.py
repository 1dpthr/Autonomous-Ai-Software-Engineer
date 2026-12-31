import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable, Iterator
from uuid import uuid4

from .settings import DATABASE_PATH, DATA_DIR


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize() -> None:
    with _connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                srs_filename TEXT NOT NULL,
                srs_text TEXT NOT NULL,
                requirements_json TEXT NOT NULL,
                generated_files_json TEXT NOT NULL DEFAULT '{}',
                generated_requirements_json TEXT NOT NULL DEFAULT '[]',
                generation_mode TEXT NOT NULL DEFAULT '',
                extraction_mode TEXT NOT NULL DEFAULT 'local_template',
                provider_notice TEXT NOT NULL DEFAULT '',
                changes_json TEXT NOT NULL DEFAULT '[]',
                approved INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(projects)").fetchall()
        }
        if "extraction_mode" not in columns:
            connection.execute(
                "ALTER TABLE projects ADD COLUMN extraction_mode "
                "TEXT NOT NULL DEFAULT 'local_template'"
            )
        if "provider_notice" not in columns:
            connection.execute(
                "ALTER TABLE projects ADD COLUMN provider_notice "
                "TEXT NOT NULL DEFAULT ''"
            )
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS srs_corpus_fts
            USING fts5(filename UNINDEXED, content, tokenize='unicode61')
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS dataset_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                status TEXT NOT NULL DEFAULT 'empty',
                document_count INTEGER NOT NULL DEFAULT 0,
                indexed_at TEXT NOT NULL DEFAULT '',
                skipped_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT '',
                error_details_json TEXT NOT NULL DEFAULT '[]'
            )
            """
        )
        connection.execute(
            "INSERT OR IGNORE INTO dataset_state (id) VALUES (1)"
        )


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    project = dict(row)
    project["requirements"] = json.loads(project.pop("requirements_json"))
    project["generated_files"] = json.loads(project.pop("generated_files_json"))
    project["generated_requirements"] = json.loads(
        project.pop("generated_requirements_json")
    )
    project["changes"] = json.loads(project.pop("changes_json"))
    project["approved"] = bool(project["approved"])
    return project


def create_project(
    name: str,
    filename: str,
    source: str,
    requirements: list[dict[str, Any]],
    extraction_mode: str = "local_template",
    provider_notice: str = "",
) -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    project_id = str(uuid4())
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO projects
                (id, name, srs_filename, srs_text, requirements_json,
                 extraction_mode, provider_notice, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                project_id,
                name,
                filename,
                source,
                json.dumps(requirements),
                extraction_mode,
                provider_notice,
                now,
                now,
            ),
        )
        row = connection.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
    return _decode(row)


def list_projects() -> list[dict[str, Any]]:
    with _connect() as connection:
        rows = connection.execute(
            "SELECT * FROM projects ORDER BY updated_at DESC"
        ).fetchall()
    return [_decode(row) for row in rows]


def get_project(project_id: str) -> dict[str, Any] | None:
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
    return _decode(row) if row else None


def update_revision(
    project_id: str,
    filename: str,
    source: str,
    requirements: list[dict[str, Any]],
    changes: list[dict[str, Any]],
    extraction_mode: str,
    provider_notice: str,
) -> dict[str, Any] | None:
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as connection:
        cursor = connection.execute(
            """
            UPDATE projects
            SET srs_filename = ?, srs_text = ?, requirements_json = ?,
                changes_json = ?, extraction_mode = ?, provider_notice = ?,
                approved = 0, updated_at = ?
            WHERE id = ?
            """,
            (
                filename,
                source,
                json.dumps(requirements),
                json.dumps(changes),
                extraction_mode,
                provider_notice,
                now,
                project_id,
            ),
        )
        if cursor.rowcount == 0:
            return None
        row = connection.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
    return _decode(row)


def save_generated_files(
    project_id: str,
    files: dict[str, str],
    requirements: list[dict[str, Any]],
    mode: str,
    provider_notice: str = "",
) -> dict[str, Any] | None:
    with _connect() as connection:
        cursor = connection.execute(
            """
            UPDATE projects
            SET generated_files_json = ?, generated_requirements_json = ?,
                generation_mode = ?, provider_notice = ?, approved = 0,
                updated_at = ?
            WHERE id = ?
            """,
            (
                json.dumps(files),
                json.dumps(requirements, sort_keys=True),
                mode,
                provider_notice,
                datetime.now(timezone.utc).isoformat(),
                project_id,
            ),
        )
        if cursor.rowcount == 0:
            return None
    return get_project(project_id)


def begin_dataset_index() -> dict[str, Any]:
    with _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            """
            UPDATE dataset_state
            SET status = 'indexing', last_error = '', error_details_json = '[]',
                skipped_count = 0
            WHERE id = 1 AND status != 'indexing'
            """
        )
        if cursor.rowcount == 0:
            raise RuntimeError("The SRS corpus is already being indexed.")
    return get_dataset_state()


def finish_dataset_index(
    status: str,
    document_count: int | None = None,
    skipped_count: int = 0,
    indexed_at: str | None = None,
    last_error: str = "",
    error_details: list[str] | None = None,
) -> None:
    with _connect() as connection:
        connection.execute(
            """
            UPDATE dataset_state
            SET status = ?, document_count = COALESCE(?, document_count),
                skipped_count = ?, indexed_at = COALESCE(?, indexed_at),
                last_error = ?, error_details_json = ?
            WHERE id = 1
            """,
            (
                status,
                document_count,
                skipped_count,
                indexed_at,
                last_error,
                json.dumps((error_details or [])[:20]),
            ),
        )


def get_dataset_state() -> dict[str, Any]:
    with _connect() as connection:
        row = connection.execute(
            "SELECT status, document_count, indexed_at, skipped_count, "
            "last_error, error_details_json FROM dataset_state WHERE id = 1"
        ).fetchone()
    state = dict(row)
    state["error_details"] = json.loads(state.pop("error_details_json"))
    return state


def replace_corpus(documents: Iterable[tuple[str, str]]) -> int:
    with _connect() as connection:
        connection.execute("DELETE FROM srs_corpus_fts")
        count = 0
        for filename, content in documents:
            connection.execute(
                "INSERT INTO srs_corpus_fts (filename, content) VALUES (?, ?)",
                (filename, content),
            )
            count += 1
        if count == 0:
            raise ValueError("No readable SRS documents were found to index.")
    return count


def search_corpus(query: str, limit: int = 3) -> list[dict[str, str]]:
    stop_words = {"the", "and", "for", "with", "shall", "system", "from", "that"}
    words = re.findall(r"[a-zA-Z0-9_]{2,}", query.lower())
    terms = list(dict.fromkeys(word for word in words if word not in stop_words))[:20]
    if not terms:
        terms = list(dict.fromkeys(words))[:10]
    if not terms:
        return []
    match_query = " OR ".join(f'"{term}"' for term in terms)
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT filename,
                   snippet(srs_corpus_fts, 1, '[[', ']]', ' … ', 24) AS excerpt
            FROM srs_corpus_fts
            WHERE srs_corpus_fts MATCH ?
            ORDER BY bm25(srs_corpus_fts)
            LIMIT ?
            """,
            (match_query, limit),
        ).fetchall()
    return [{"filename": row["filename"], "excerpt": row["excerpt"]} for row in rows]


def approve_project(project_id: str) -> dict[str, Any] | None:
    with _connect() as connection:
        row = connection.execute(
            "SELECT requirements_json, generated_files_json, generated_requirements_json "
            "FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if row is None:
            return None
        if (
            not json.loads(row["generated_files_json"])
            or json.loads(row["requirements_json"])
            != json.loads(row["generated_requirements_json"])
        ):
            raise ValueError("Generate files for the current SRS revision before approving it.")
        cursor = connection.execute(
            "UPDATE projects SET approved = 1, updated_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), project_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_project(project_id)
