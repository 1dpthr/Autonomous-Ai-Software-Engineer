# AISE

AISE turns a Software Requirements Specification (SRS) into a traceable
full-stack project, including its user interface, backend, and tests. It
compares SRS revisions, tracks affected files, and — after approval — pushes
the generated code to GitHub through the repository's CI/CD pipeline
(GitHub Actions).

Generated code is never executed by the AISE server. GitHub publishing requires
approval; AISE pushes the code to a branch whose CI/CD checks run on GitHub.
Merging that branch (or pushing a `v*` tag) publishes the release — AISE does
not merge or deploy on its own.

## Requirements

- Python 3.11 or newer
- Node.js 20 or newer and npm
- Ollama for local model inference
- A GitHub fine-grained token for CI/CD publishing (optional)

## Run locally

1. Copy `backend\.env.example` to `backend\.env`. Install Ollama and pull the
   configured model. For GitHub publishing, set `GITHUB_TOKEN` in `backend\.env`;
   never put tokens in the example file or browser.
2. In a terminal, install and start the API:

   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   uvicorn app.main:app --reload
   ```

3. In a second terminal, install and start the web app:

   ```powershell
   npm install
   npm run dev
   ```

4. Open `http://localhost:3000`. The API is available at `http://localhost:8000`.

The backend creates a local SQLite database under `backend\data` on first run.
Set `AISE_DATA_DIR` to use another directory. This is a single-user local
application; add authentication and production hardening before exposing it to
the public internet.

## Publishing AISE

When AISE is hosted, end users do not install Ollama. Run the local model on
the backend host, or configure `AISE_LOCAL_LLM_BASE_URL` to reach the model
service you operate. `127.0.0.1` refers to the backend host, not each user's
computer. AISE does not send SRS data to an online model provider.

GitHub publishing uses a server-side fine-grained token with repository
**Contents: Read and write** and **Pull requests: Read and write** permissions.
After the generated version is approved, AISE pushes it to a branch in the
target repository; the repository's CI/CD pipeline (GitHub Actions) then tests
and builds the pushed code. Do not expose the token to the browser. Enable
required status checks and branch protection in the destination repository
before merging.

The current SRS corpus and project database use the backend filesystem and
SQLite. For a deployment, mount persistent storage for `AISE_DATA_DIR` and
`AISE_DATASET_DIR`; ephemeral containers can lose indexed documents and project
data. The current design is a single-backend starting point, not a horizontally
scaled public service.

## Local model and SRS corpus

AISE uses only the configured local Ollama model. If the model is unavailable
or returns invalid output, AISE reports the error and uses its deterministic
traceability template instead.

1. Install [Ollama for Windows](https://ollama.com/download) and pull the
   configured small model:

   ```powershell
   ollama pull qwen3.5:4b
   ```

2. Keep Ollama running on the machine hosting the backend while AISE is in use.
   The default local endpoint is
   `http://127.0.0.1:11434`; model and context settings are in
   `backend\.env.example`. The 4B model is intended as a CPU-friendly starting
   point, but inference will be slower without a suitable GPU.
3. To add SRS examples, place licensed `.txt`, `.md`, `.pdf`, or `.docx` files
   under `backend\srs-corpus`, then choose **Index local corpus** in the UI.
   AISE builds a local SQLite full-text index and retrieves a few relevant
   snippets for Ollama. All retrieval and model inference stay on the backend.
   The index supports up to 50,000 documents, 10 MiB per file, and 5 GiB total.

This is retrieval-augmented generation (RAG), not fine-tuning: it does not
change model weights, helps avoid overfitting across different SRS projects,
and does not guarantee error-free output. The bundled trained models classify
requirements and retrieve related diagrams; they do not generate application
code. The configured Ollama language model performs local code generation.
AISE has no SRS dataset bundled; retrieval remains empty until you add a
dataset you are authorized to use. Review generated code and tests before
running or publishing them.

## Workflow

1. Upload a `.txt`, `.md`, `.pdf`, or `.docx` SRS (maximum 10 MiB).
2. Review extracted requirements and acceptance criteria.
3. Generate the frontend, backend, and tests through the local model in
   separate focused steps. If local inference fails, AISE clearly reports its
   deterministic traceability-template fallback.
4. Review the generated application UI in the **UI Preview** tab — the actual
   interface generated from your SRS (`frontend/preview.html`). Chat with the
   local model to request focused project changes; each change updates the
   generated files (including the preview) and requires approval again before
   publishing.
5. Upload a revised SRS to see added, changed, removed, and unchanged requirements
   and which generated files may be affected.
6. Enter a GitHub `owner/repository` (or repository URL) in Source Control and
   choose **Push via CI/CD pipeline**. After review and approval, AISE pushes
   the generated code to a branch in that repository, where the generated
   GitHub Actions workflow tests and builds it. Merging the branch — or pushing
   a `v*` tag — publishes the release. If the generated workflow is new to that
   repository, it becomes active once the pushed code lands on the default branch.

If Ollama is unavailable, the deterministic fallback is a traceability starter,
not a domain-specific implementation. Review AI-generated code and tests before
merging, and add domain acceptance tests before production use.
Stable SRS IDs (for example `FR-001`) make change tracking more reliable;
AI-assisted revisions also receive the previous requirement list to preserve IDs
where behavior still matches.

AISE itself includes [a GitHub Actions workflow](.github/workflows/ci.yml) that
runs backend tests, frontend lint/build, and dependency auditing. A `v*` tag
publishes a ZIP GitHub Release. Generated projects include their own test/build
workflow and publish a ZIP release in the same way; live cloud hosting is not
configured by default.

## Configuration

See [`backend/.env.example`](backend/.env.example) for supported settings.
`AISE_LOCAL_LLM_BASE_URL` and `AISE_LOCAL_LLM_MODEL` select Ollama. `GITHUB_TOKEN`
is read only by the backend and is required only for CI/CD publishing.
