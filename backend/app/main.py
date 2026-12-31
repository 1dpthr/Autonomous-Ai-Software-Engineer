import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from . import store
from .corpus import index_corpus
from .github import GitHubError, publish_project as publish_project_to_github
from .generation import (
    analyze_changes,
    analyze_changes_with_ai,
    apply_project_change,
    create_bundle,
    create_preview_html,
    extract_requirements_with_ai,
    generate_locally,
    generate_with_ai,
)
from .llm import ProviderError, local_model_status
from .requirement_classifier import classify_requirements, classifier_status
from .settings import (
    BACKEND_DIR,
    DATASET_DIR,
    GITHUB_TOKEN,
    LOCAL_AGENT_ENABLED,
    LOCAL_LLM_MODEL,
    MAX_UPLOAD_BYTES,
)
from .srs import compare_requirements, extract_locally, read_srs


store.initialize()
app = FastAPI(title="AISE API", version="0.1.0")
origins = [
    origin.strip()
    for origin in os.getenv(
        "AISE_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class PublishRequest(BaseModel):
    repository: str


class ProjectChangeRequest(BaseModel):
    message: str


def _extract_requirements(
    source: str, previous_requirements: list[dict[str, Any]] | None = None
) -> tuple[list[dict[str, Any]], str, str]:
    try:
        requirements, _, _ = extract_requirements_with_ai(
            source, previous_requirements
        )
        extraction_mode = "local_agent"
        provider_notice = ""
    except (ProviderError, ValueError) as error:
        requirements = extract_locally(source)
        extraction_mode = "local_template"
        provider_notice = (
            "The local model was unavailable; local requirement parsing was used. "
            + str(error)
        )

    requirements, classifier_state = classify_requirements(requirements)
    if classifier_state != "ready":
        provider_notice = "; ".join(
            part
            for part in (
                provider_notice,
                "The trained requirement classifier is unavailable "
                f"({classifier_state}); category suggestions were not added.",
            )
            if part
        )
    return requirements, extraction_mode, provider_notice


def _public_project(project: dict[str, Any]) -> dict[str, Any]:
    is_legacy_online_generation = project.get("generation_mode") == "cloud_ai"
    is_stale = is_legacy_online_generation or (
        bool(project["generated_files"])
        and project["requirements"] != project["generated_requirements"]
    )
    provider_notice = project["provider_notice"]
    if "cloud" in provider_notice.casefold() or "openai" in provider_notice.casefold():
        provider_notice = (
            "This project predates the current local generation workflow. "
            "Regenerate it with the local model before publishing."
        )
    preview_html = project["generated_files"].get("frontend/preview.html", "")
    has_generated_preview = bool(
        preview_html and "<!-- aise:starter-preview -->" not in preview_html
    )
    return {
        key: value
        for key, value in project.items()
        if key not in {"srs_text", "generated_requirements", "generated_files"}
    } | {
        "provider_notice": provider_notice,
        "generated_file_paths": sorted(project["generated_files"]),
        "preview_mode": (
            "generated"
            if has_generated_preview
            else "requirement_storyboard"
            if project["generated_files"]
            else "not_generated"
        ),
        "generation_status": (
            "not_generated"
            if not project["generated_files"]
            else "stale"
            if is_stale
            else "ready"
        ),
    }


def _require_project(project_id: str) -> dict[str, Any]:
    project = store.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return project


def _read_upload(upload: UploadFile) -> tuple[str, str]:
    filename = Path(upload.filename or "requirements.txt").name
    try:
        content = upload.file.read(MAX_UPLOAD_BYTES + 1)
        return filename, read_srs(filename, content)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "local_agent_enabled": LOCAL_AGENT_ENABLED,
        "local_model": LOCAL_LLM_MODEL,
        "local_model_status": local_model_status(),
        "requirement_classifier_status": classifier_status(),
        "github_publish_configured": bool(GITHUB_TOKEN),
        "corpus_documents": store.get_dataset_state()["document_count"],
    }


@app.get("/api/dataset")
def dataset_status() -> dict[str, Any]:
    state = store.get_dataset_state()
    state["directory"] = (
        DATASET_DIR.relative_to(BACKEND_DIR).as_posix()
        if DATASET_DIR.is_relative_to(BACKEND_DIR)
        else "custom configured directory"
    )
    return state


def _run_dataset_index() -> None:
    try:
        result = index_corpus()
    except (OSError, ValueError, sqlite3.Error) as error:
        store.finish_dataset_index(status="failed", last_error=str(error))
        raise
    store.finish_dataset_index(
        status="ready_with_warnings" if result["skipped_count"] else "ready",
        document_count=result["document_count"],
        skipped_count=result["skipped_count"],
        indexed_at=result["indexed_at"],
        error_details=result["error_details"],
    )


@app.post("/api/dataset/index", status_code=202)
def start_dataset_index(background_tasks: BackgroundTasks) -> dict[str, Any]:
    try:
        state = store.begin_dataset_index()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    background_tasks.add_task(_run_dataset_index)
    return state


@app.get("/api/projects")
def projects() -> list[dict[str, Any]]:
    return [_public_project(project) for project in store.list_projects()]


@app.post("/api/projects", status_code=201)
def create_project(file: UploadFile = File(...)) -> dict[str, Any]:
    filename, source = _read_upload(file)
    try:
        requirements, extraction_mode, provider_notice = _extract_requirements(source)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    name = Path(filename).stem.strip() or "New project"
    project = store.create_project(
        name,
        filename,
        source,
        requirements,
        extraction_mode,
        provider_notice,
    )
    return _public_project(project)


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict[str, Any]:
    return _public_project(_require_project(project_id))


@app.get("/api/projects/{project_id}/preview", response_class=HTMLResponse)
def preview_project(project_id: str) -> HTMLResponse:
    project = _require_project(project_id)
    preview = project["generated_files"].get("frontend/preview.html")
    if preview is None:
        if not project["generated_files"]:
            raise HTTPException(
                status_code=409,
                detail="Generate the project before opening its UI preview.",
            )
        preview = create_preview_html(project["requirements"], project["name"])
    return HTMLResponse(
        preview,
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; script-src 'none'; connect-src 'none'; "
                "img-src data:; style-src 'unsafe-inline'; font-src data:; "
                "form-action 'none'; base-uri 'none'; object-src 'none'"
            ),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )


@app.post("/api/projects/{project_id}/revision")
def revise_project(project_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    current = _require_project(project_id)
    filename, source = _read_upload(file)
    try:
        requirements, extraction_mode, provider_notice = _extract_requirements(
            source, current["requirements"]
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    changes = compare_requirements(current["requirements"], requirements)
    changed = any(change["status"] != "unchanged" for change in changes)
    if current["generated_files"] and changed:
        try:
            changes, _, impact_fallback = analyze_changes_with_ai(
                changes, current["generated_files"]
            )
            if impact_fallback:
                provider_notice = "; ".join(
                    part for part in (provider_notice, impact_fallback) if part
                )
        except (ProviderError, ValueError) as error:
            changes = analyze_changes(changes, current["generated_files"])
            provider_notice = "; ".join(
                part
                for part in (
                    provider_notice,
                    "Local model impact analysis was unavailable; file traceability was used. "
                    + str(error),
                )
                if part
            )
    else:
        changes = analyze_changes(changes, current["generated_files"])
    updated = store.update_revision(
        project_id,
        filename,
        source,
        requirements,
        changes,
        extraction_mode,
        provider_notice,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _public_project(updated)


@app.post("/api/projects/{project_id}/generate")
def generate_project(project_id: str) -> dict[str, Any]:
    project = _require_project(project_id)
    provider_notice = project["provider_notice"]
    try:
        files, _, _ = generate_with_ai(project["requirements"], project["name"])
        mode = "local_agent"
    except (ProviderError, ValueError) as error:
        files = generate_locally(project["requirements"], project["name"])
        mode = "local_template"
        provider_notice = (
            "The local model was unavailable; an SRS-driven project app and UI preview were generated locally. "
            + str(error)
        )
    updated = store.save_generated_files(
        project_id,
        files,
        project["requirements"],
        mode,
        provider_notice,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _public_project(updated) | {"generation_mode": mode}


@app.post("/api/projects/{project_id}/chat")
def chat_project(
    project_id: str, request: ProjectChangeRequest
) -> dict[str, Any]:
    project = _require_project(project_id)
    public = _public_project(project)
    if public["generation_status"] != "ready":
        raise HTTPException(
            status_code=409,
            detail="Generate the latest project version before requesting chat changes.",
        )
    if not request.message.strip():
        raise HTTPException(status_code=422, detail="Describe the project change you want.")
    if len(request.message) > 4_000:
        raise HTTPException(
            status_code=422,
            detail="Keep project change requests under 4,000 characters.",
        )
    try:
        files, summary = apply_project_change(
            project["requirements"], project["generated_files"], request.message
        )
    except ProviderError as error:
        raise HTTPException(
            status_code=503, detail=f"The local model could not update the project: {error}"
        ) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    updated = store.save_generated_files(
        project_id,
        files,
        project["requirements"],
        "local_agent",
        project["provider_notice"],
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"project": _public_project(updated), "summary": summary}


@app.post("/api/projects/{project_id}/approve")
def approve_project(project_id: str) -> dict[str, Any]:
    _require_project(project_id)
    try:
        project = store.approve_project(project_id)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found.")
    return _public_project(project)


@app.get("/api/projects/{project_id}/export")
def export_project(project_id: str) -> Response:
    project = _require_project(project_id)
    public = _public_project(project)
    if not public["approved"]:
        raise HTTPException(
            status_code=409,
            detail="Approve the generated files for this SRS revision before exporting.",
        )
    if public["generation_status"] != "ready":
        raise HTTPException(
            status_code=409,
            detail="Regenerate files for the latest SRS revision before exporting.",
        )
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", project["name"]).strip("-") or "aise-project"
    return Response(
        content=create_bundle(project),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'},
    )


@app.post("/api/projects/{project_id}/publish")
def publish_project(project_id: str, request: PublishRequest) -> dict[str, str]:
    project = _require_project(project_id)
    public = _public_project(project)
    if not public["approved"]:
        raise HTTPException(
            status_code=409,
            detail="Review and approve this generated version before creating a pull request.",
        )
    if public["generation_status"] != "ready":
        raise HTTPException(
            status_code=409,
            detail="Regenerate files for the latest SRS revision before publishing.",
        )
    if not GITHUB_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="GitHub publishing is not configured on the backend.",
        )
    try:
        return publish_project_to_github(
            request.repository,
            project["name"],
            project_id,
            project["generated_files"],
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except GitHubError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
