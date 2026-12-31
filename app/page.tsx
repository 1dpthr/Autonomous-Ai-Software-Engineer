"use client";

import {
  type ChangeEvent,
  type FormEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

const API_URL = (
  process.env.NEXT_PUBLIC_AISE_API_URL ?? "http://localhost:8000"
).replace(/\/$/, "");

type Requirement = {
  id: string;
  text: string;
  acceptance_criteria: string[];
  predicted_categories?: {
    code: string;
    name: string;
    confidence: number;
  }[];
  status?: "added" | "changed" | "removed" | "unchanged";
  affected_files?: string[];
  impact_reason?: string;
  recommended_tests?: string[];
  impact_method?: "ai" | "traceability";
};

type Project = {
  id: string;
  name: string;
  srs_filename: string;
  requirements: Requirement[];
  changes: Requirement[];
  generated_file_paths: string[];
  preview_mode: "generated" | "requirement_storyboard" | "not_generated";
  generation_status: "not_generated" | "stale" | "ready";
  extraction_mode: "local_agent" | "local_template";
  generation_mode?: "local_agent" | "local_template";
  provider_notice: string;
  approved: boolean;
  updated_at: string;
};

type Health = {
  local_agent_enabled: boolean;
  local_model: string;
  local_model_status: "ready" | "model_missing" | "not_running" | "disabled";
  requirement_classifier_status: "ready" | "model_missing" | "invalid_model";
  github_publish_configured: boolean;
};

type PublishResult = {
  repository: string;
  branch: string;
  base_branch: string;
  pull_request_url: string;
};

type ChatMessage = {
  role: "user" | "assistant";
  content: string;
};

type ChatResponse = {
  project: Project;
  summary: string;
};

type CorpusStatus = {
  status: "empty" | "indexing" | "ready" | "ready_with_warnings" | "failed";
  document_count: number;
  skipped_count: number;
  directory: string;
  last_error: string;
  error_details: string[];
};

type SideView = "explorer" | "source" | "assistant" | "ai";
type EditorTab = "preview" | "overview" | "requirements" | "revisions";

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail ?? `Request failed (${response.status}).`);
  }
  return response.json() as Promise<T>;
}

function fileBadge(path: string): { label: string; className: string } {
  const name = path.split("/").pop() ?? path;
  if (name.endsWith(".html")) return { label: "<>", className: "badge-html" };
  if (name.endsWith(".tsx") || name.endsWith(".ts")) return { label: "TS", className: "badge-ts" };
  if (name.endsWith(".css")) return { label: "#", className: "badge-css" };
  if (name.endsWith(".py")) return { label: "PY", className: "badge-py" };
  if (name.endsWith(".json")) return { label: "{}", className: "badge-json" };
  if (name.endsWith(".yml") || name.endsWith(".yaml")) return { label: "YML", className: "badge-yml" };
  if (name.endsWith(".md")) return { label: "MD", className: "badge-md" };
  return { label: "•", className: "badge-file" };
}

function FileBadge({ path }: { path: string }) {
  const badge = fileBadge(path);
  return (
    <span className={`file-badge ${badge.className}`} aria-hidden="true">
      {badge.label}
    </span>
  );
}

function RequirementList({
  requirements,
  showChanges = false,
}: {
  requirements: Requirement[];
  showChanges?: boolean;
}) {
  if (requirements.length === 0) {
    return <p className="muted">No requirement changes to show.</p>;
  }

  return (
    <div className="requirement-list">
      {requirements.map((requirement) => (
        <article className="requirement" key={`${requirement.id}-${requirement.status ?? ""}`}>
          <div className="requirement-heading">
            <span className="requirement-id">{requirement.id}</span>
            {showChanges && requirement.status && (
              <span className={`tag tag-${requirement.status}`}>{requirement.status}</span>
            )}
          </div>
          <p>{requirement.text}</p>
          {requirement.predicted_categories && requirement.predicted_categories.length > 0 && (
            <div className="requirement-categories">
              <span>Classifier suggestions:</span>
              {requirement.predicted_categories.map((category) => (
                <span className="category-tag" key={category.code} title={`Taxonomy ${category.code}`}>
                  {category.name} <small>{Math.round(category.confidence * 100)}%</small>
                </span>
              ))}
            </div>
          )}
          {requirement.acceptance_criteria.length > 0 && (
            <ul className="criteria">
              {requirement.acceptance_criteria.map((criterion, index) => (
                <li key={`${requirement.id}-${index}`}>{criterion}</li>
              ))}
            </ul>
          )}
          {requirement.affected_files && requirement.affected_files.length > 0 && (
            <div className="affected-files">
              <span>Potential ripple:</span>
              {requirement.affected_files.map((path) => (
                <code key={path}>{path}</code>
              ))}
            </div>
          )}
          {requirement.impact_reason && (
            <p className="impact-reason">
              {requirement.impact_method === "ai" ? "AI impact analysis: " : ""}
              {requirement.impact_reason}
            </p>
          )}
          {requirement.recommended_tests && requirement.recommended_tests.length > 0 && (
            <div className="recommended-tests">
              <span>Review tests:</span>
              <ul>
                {requirement.recommended_tests.map((test, index) => (
                  <li key={`${requirement.id}-test-${index}`}>{test}</li>
                ))}
              </ul>
            </div>
          )}
        </article>
      ))}
    </div>
  );
}

function ArtifactSummary({ paths }: { paths: string[] }) {
  const groups = [
    {
      title: "User interface",
      description: "Generated app UI screens & preview",
      icon: "◉",
      includes: (path: string) => path.startsWith("frontend/"),
    },
    {
      title: "Application backend",
      description: "Services and API",
      icon: "◇",
      includes: (path: string) => path.startsWith("backend/"),
    },
    {
      title: "Quality checks",
      description: "Tests and traceability",
      icon: "✓",
      includes: (path: string) =>
        path.startsWith("tests/") ||
        path === "requirements.json" ||
        path === "traceability.json",
    },
    {
      title: "CI / CD pipeline",
      description: "GitHub Actions push → test → publish",
      icon: "↗",
      includes: (path: string) => path.startsWith(".github/workflows/"),
    },
    {
      title: "Project guide",
      description: "Setup and run instructions",
      icon: "▤",
      includes: (path: string) => path === "README.md",
    },
  ];

  return (
    <div className="artifact-grid">
      {groups.map((group) => {
        const count = paths.filter(group.includes).length;
        return (
          <article className="artifact-card" key={group.title}>
            <span className="artifact-icon" aria-hidden="true">{group.icon}</span>
            <div>
              <h4>{group.title}</h4>
              <p>{group.description}</p>
            </div>
            <strong>{count}</strong>
          </article>
        );
      })}
    </div>
  );
}

export default function Home() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState<Project | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [corpus, setCorpus] = useState<CorpusStatus | null>(null);
  const [srsFile, setSrsFile] = useState<File | null>(null);
  const [revisionFile, setRevisionFile] = useState<File | null>(null);
  const [githubRepository, setGithubRepository] = useState("");
  const [publishResult, setPublishResult] = useState<PublishResult | null>(null);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [chatInput, setChatInput] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [sideView, setSideView] = useState<SideView>("explorer");
  const [editorTab, setEditorTab] = useState<EditorTab>("preview");
  const [panelOpen, setPanelOpen] = useState(false);
  const [selectedFile, setSelectedFile] = useState("frontend/preview.html");
  const [previewReload, setPreviewReload] = useState(0);
  const [previewDevice, setPreviewDevice] = useState<"desktop" | "mobile">("desktop");
  const [projectQuery, setProjectQuery] = useState("");
  const searchRef = useRef<HTMLInputElement | null>(null);

  const refreshProjects = useCallback(async () => {
    const items = await apiRequest<Project[]>("/api/projects");
    setProjects(items);
    return items;
  }, []);

  const refreshLocalStatus = useCallback(async () => {
    const [healthStatus, corpusStatus] = await Promise.all([
      apiRequest<Health>("/api/health"),
      apiRequest<CorpusStatus>("/api/dataset"),
    ]);
    setHealth(healthStatus);
    setCorpus(corpusStatus);
  }, []);

  const showError = useCallback((reason: unknown) => {
    setNotice("");
    setError(reason instanceof Error ? reason.message : "Something went wrong.");
    setPanelOpen(true);
  }, []);

  const runAction = async (label: string, action: () => Promise<void>) => {
    setBusy(label);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (reason) {
      showError(reason);
    } finally {
      setBusy("");
    }
  };

  const loadProject = async (id: string) => {
    const result = await apiRequest<Project>(`/api/projects/${id}`);
    setProject(result);
    setSelectedFile("frontend/preview.html");
  };

  useEffect(() => {
    void Promise.all([refreshProjects(), refreshLocalStatus()]).catch(showError);
  }, [refreshProjects, refreshLocalStatus, showError]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "p") {
        event.preventDefault();
        setSideView("explorer");
        window.setTimeout(() => searchRef.current?.focus(), 0);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const stats = useMemo(() => {
    const changes = project?.changes ?? [];
    return {
      requirements: project?.requirements.length ?? 0,
      added: changes.filter((item) => item.status === "added").length,
      changed: changes.filter((item) => item.status === "changed").length,
      removed: changes.filter((item) => item.status === "removed").length,
    };
  }, [project]);

  const fileGroups = useMemo(() => {
    if (!project) return [];
    const groups = new Map<string, string[]>();
    for (const path of project.generated_file_paths) {
      const parts = path.split("/");
      const folder = parts.length > 1 ? parts.slice(0, -1).join(" / ") : "";
      const existing = groups.get(folder) ?? [];
      existing.push(path);
      groups.set(folder, existing);
    }
    return [...groups.entries()];
  }, [project]);

  const filteredProjects = useMemo(() => {
    const query = projectQuery.trim().toLowerCase();
    if (!query) return projects;
    return projects.filter((item) => item.name.toLowerCase().includes(query));
  }, [projects, projectQuery]);

  const uploadSrs = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    if (!srsFile) {
      setError("Choose an SRS file first.");
      return;
    }
    await runAction("upload", async () => {
      const body = new FormData();
      body.append("file", srsFile);
      const created = await apiRequest<Project>("/api/projects", {
        method: "POST",
        body,
      });
      setProject(created);
      setPublishResult(null);
      setChatMessages([]);
      setChatInput("");
      setSrsFile(null);
      setSelectedFile("frontend/preview.html");
      setEditorTab("preview");
      form.reset();
      await refreshProjects();
      setNotice(`Created ${created.name} with ${created.requirements.length} requirements.`);
    });
  };

  const uploadRevision = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    if (!project || !revisionFile) {
      setError("Choose a revised SRS file first.");
      return;
    }
    await runAction("revision", async () => {
      const body = new FormData();
      body.append("file", revisionFile);
      const updated = await apiRequest<Project>(`/api/projects/${project.id}/revision`, {
        method: "POST",
        body,
      });
      setProject(updated);
      setPublishResult(null);
      setChatMessages([]);
      setChatInput("");
      setRevisionFile(null);
      form.reset();
      await refreshProjects();
      setNotice("SRS revision compared. Review the impacted requirements and regenerate before exporting.");
    });
  };

  const generate = async () => {
    if (!project) return;
    await runAction("generate", async () => {
      const generated = await apiRequest<Project>(
        `/api/projects/${project.id}/generate`,
        { method: "POST" },
      );
      setProject(generated);
      setPublishResult(null);
      setChatMessages([]);
      setChatInput("");
      setSelectedFile("frontend/preview.html");
      setEditorTab("preview");
      await refreshProjects();
      setNotice(
        generated.generation_mode === "local_agent"
          ? "Project generated. The UI Preview tab now shows the generated application interface."
          : "Project app and interactive UI preview generated from your SRS. Start Ollama for LLM-refined custom code.",
      );
    });
  };

  const publishToGitHub = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!project) return;
    await runAction("publish", async () => {
      const result = await apiRequest<PublishResult>(
        `/api/projects/${project.id}/publish`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ repository: githubRepository }),
        },
      );
      setPublishResult(result);
      setPanelOpen(true);
      setNotice(
        `Pushed to ${result.repository} via CI/CD pipeline (branch ${result.branch}). GitHub Actions will test and build the pushed code.`,
      );
    });
  };

  const chatChange = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!project) return;
    const message = chatInput.trim();
    if (!message) {
      setError("Describe the project change you want.");
      return;
    }
    setChatMessages((current) => [...current, { role: "user", content: message }]);
    await runAction("chat", async () => {
      const result = await apiRequest<ChatResponse>(
        `/api/projects/${project.id}/chat`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message }),
        },
      );
      setProject(result.project);
      setPublishResult(null);
      setChatInput("");
      setSelectedFile("frontend/preview.html");
      await refreshProjects();
      setChatMessages((current) => [
        ...current,
        { role: "assistant", content: result.summary },
      ]);
      setNotice("Project updated. Review the new UI preview and approve before pushing via CI/CD.");
    });
  };

  const approve = async () => {
    if (!project) return;
    await runAction("approve", async () => {
      const approved = await apiRequest<Project>(
        `/api/projects/${project.id}/approve`,
        { method: "POST" },
      );
      setProject(approved);
      await refreshProjects();
      setNotice("This generated version is approved — ready to download or push via CI/CD.");
    });
  };

  const indexCorpus = async () => {
    await runAction("corpus", async () => {
      const started = await apiRequest<CorpusStatus>("/api/dataset/index", {
        method: "POST",
      });
      setCorpus(started);
      let latest = started;
      for (let attempt = 0; attempt < 600 && latest.status === "indexing"; attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, 2000));
        latest = await apiRequest<CorpusStatus>("/api/dataset");
        setCorpus(latest);
      }
      if (latest.status === "indexing") {
        throw new Error("Indexing is still running. Check the corpus status again shortly.");
      }
      if (latest.status === "failed") {
        throw new Error(latest.last_error || "Corpus indexing failed.");
      }
      await refreshLocalStatus();
      setNotice(
        `Indexed ${latest.document_count} SRS documents locally; skipped ${latest.skipped_count}.`,
      );
    });
  };

  const selectProjectById = async (id: string) => {
    setError("");
    setNotice("");
    if (!id) {
      setProject(null);
      setPublishResult(null);
      setChatMessages([]);
      setChatInput("");
      return;
    }
    try {
      await loadProject(id);
      setPublishResult(null);
      setChatMessages([]);
      setChatInput("");
    } catch (reason) {
      showError(reason);
    }
  };

  const openGeneratedFile = (path: string) => {
    setSelectedFile(path);
    if (path.startsWith(".github/workflows/")) {
      setSideView("source");
    } else if (path === "requirements.json" || path === "traceability.json") {
      setEditorTab("requirements");
    } else if (path.startsWith("frontend/")) {
      setEditorTab("preview");
    } else {
      setEditorTab("overview");
    }
  };

  const openSourceControl = () => {
    setSideView("source");
    setEditorTab("overview");
  };

  const isBusy = busy !== "";
  const branchName = publishResult?.branch ?? "main";
  const previewSlug = (project?.name ?? "generated-app")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "") || "generated-app";

  const outputLines: { text: string; kind: "info" | "success" | "error" }[] = [
    {
      text: `$ AISE workspace ready — model: ${health?.local_model ?? "checking…"}${
        health ? ` (${health.local_model_status.replaceAll("_", " ")})` : ""
      }`,
      kind: "info",
    },
    ...(project
      ? [
          {
            text: `$ project "${project.name}" · status: ${project.generation_status.replaceAll("_", " ")} · ${project.generated_file_paths.length} generated files`,
            kind: "info" as const,
          },
        ]
      : []),
    ...(corpus
      ? [
          {
            text: `$ SRS corpus: ${corpus.document_count} documents indexed (${corpus.status.replaceAll("_", " ")})`,
            kind: "info" as const,
          },
        ]
      : []),
    ...(busy ? [{ text: `$ running: ${busy}…`, kind: "info" as const }] : []),
    ...(notice ? [{ text: `✓ ${notice}`, kind: "success" as const }] : []),
    ...(error ? [{ text: `✗ ${error}`, kind: "error" as const }] : []),
    ...(publishResult
      ? [
          {
            text: `$ pushed "${publishResult.branch}" → ${publishResult.repository} (base: ${publishResult.base_branch})`,
            kind: "success" as const,
          },
          {
            text: `$ CI/CD pipeline: https://github.com/${publishResult.repository}/actions`,
            kind: "success" as const,
          },
        ]
      : []),
  ];

  const renderPublishResult = () =>
    publishResult ? (
      <div className="publish-result">
        <div className="publish-result-row">
          <span>Repository</span>
          <code>{publishResult.repository}</code>
        </div>
        <div className="publish-result-row">
          <span>Branch pushed</span>
          <code>{publishResult.branch}</code>
        </div>
        <div className="publish-result-row">
          <span>Base branch</span>
          <code>{publishResult.base_branch}</code>
        </div>
        <div className="publish-result-links">
          <a href={publishResult.pull_request_url} target="_blank" rel="noreferrer">
            View pushed code &amp; CI/CD checks <span aria-hidden="true">↗</span>
          </a>
          <a
            href={`https://github.com/${publishResult.repository}/actions`}
            target="_blank"
            rel="noreferrer"
          >
            Open GitHub Actions pipeline <span aria-hidden="true">↗</span>
          </a>
        </div>
        <p className="publish-note">
          The CI/CD workflow tests and builds the pushed branch. Merge it (or push a
          <code> v* </code> tag) to publish the release.
        </p>
      </div>
    ) : null;

  const renderPublishForm = (idPrefix: string) => (
    <form className="publish-form" onSubmit={(event) => void publishToGitHub(event)}>
      <label className="field-label" htmlFor={`${idPrefix}-github-repository`}>
        GitHub repository link
      </label>
      <input
        id={`${idPrefix}-github-repository`}
        className="text-input"
        value={githubRepository}
        onChange={(event) => setGithubRepository(event.target.value)}
        placeholder="owner/repository or https://github.com/owner/repository"
        autoComplete="off"
        required
      />
      <button
        className="button button-primary full-width"
        type="submit"
        disabled={
          isBusy ||
          !health?.github_publish_configured ||
          !project?.approved ||
          project?.generation_status !== "ready"
        }
      >
        {busy === "publish" ? "Pushing via CI/CD…" : "↗ Push via CI/CD pipeline"}
      </button>
      {!health?.github_publish_configured ? (
        <p className="publish-note">
          Configure a fine-grained GitHub token on the backend to enable pushing. Do not paste a token here.
        </p>
      ) : !project?.approved ? (
        <p className="publish-note">Review and approve the generated version to enable CI/CD publishing.</p>
      ) : project.generation_status !== "ready" ? (
        <p className="publish-note">Regenerate the project for the latest SRS revision before pushing.</p>
      ) : (
        <p className="publish-note">
          Pushes the approved code to your repository; GitHub Actions (CI/CD) then tests and builds it.
        </p>
      )}
      {renderPublishResult()}
    </form>
  );

  const renderExplorer = () => (
    <>
      <div className="side-section-label">{project?.name ?? "AISE Workspace"}</div>
      <label className="field-label" htmlFor="project-search">Projects</label>
      <div className="project-list" role="listbox" aria-label="Projects">
        {filteredProjects.length === 0 ? (
          <p className="muted side-note">
            {projects.length === 0 ? "No projects yet. Create one from an SRS below." : "No projects match your search."}
          </p>
        ) : (
          filteredProjects.map((item) => (
            <button
              type="button"
              role="option"
              aria-selected={project?.id === item.id}
              className={`project-row ${project?.id === item.id ? "project-row-active" : ""}`}
              key={item.id}
              onClick={() => void selectProjectById(item.id)}
            >
              <span className="project-row-icon" aria-hidden="true">▸</span>
              <span className="project-row-name">{item.name}</span>
              <span className="project-row-count">{item.requirements.length} req</span>
            </button>
          ))
        )}
      </div>

      <div className="side-divider" />
      <div className="side-section-label">New Project</div>
      <form onSubmit={(event) => void uploadSrs(event)}>
        <label className="field-label" htmlFor="srs-file">Software requirements (SRS)</label>
        <label className="upload-box" htmlFor="srs-file">
          <span className="upload-icon">↑</span>
          <span className="upload-title">{srsFile?.name ?? "Choose an SRS file"}</span>
          <span className="upload-hint">TXT, Markdown, PDF, or DOCX · 10 MB max</span>
          <input
            id="srs-file"
            type="file"
            accept=".txt,.md,.pdf,.docx"
            onChange={(event: ChangeEvent<HTMLInputElement>) =>
              setSrsFile(event.target.files?.[0] ?? null)
            }
          />
        </label>
        <button className="button button-primary full-width" type="submit" disabled={isBusy}>
          {busy === "upload" ? "Reading requirements…" : "Create project"}
        </button>
      </form>

      {project && project.generated_file_paths.length > 0 && (
        <>
          <div className="side-divider" />
          <div className="side-section-label">Generated Files</div>
          <div className="file-tree">
            {fileGroups.map(([folder, paths]) => (
              <div className="file-tree-group" key={folder || "__root__"}>
                {folder && <div className="file-tree-folder">▾ {folder}</div>}
                {paths.map((path) => {
                  const name = path.split("/").pop() ?? path;
                  return (
                    <button
                      type="button"
                      className={`file-tree-row ${selectedFile === path ? "file-tree-row-active" : ""}`}
                      key={path}
                      title={path}
                      onClick={() => openGeneratedFile(path)}
                    >
                      <FileBadge path={path} />
                      <span>{name}</span>
                      {name === "preview.html" && <span className="file-tree-tag">UI preview</span>}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
        </>
      )}

      {project && (
        <>
          <div className="side-divider" />
          <div className="side-section-label">Source Control · CI/CD</div>
          {renderPublishForm("explorer")}
        </>
      )}
    </>
  );

  const renderSourceControl = () => (
    <>
      <div className="side-section-label">Source Control</div>
      <div className="branch-card">
        <span className="branch-icon" aria-hidden="true">⑂</span>
        <div>
          <div className="branch-name">{branchName}</div>
          <div className="branch-sub">
            {publishResult
              ? `Pushed to ${publishResult.repository}`
              : "Not pushed yet — approve a generated version, then push via CI/CD."}
          </div>
        </div>
      </div>

      <div className="side-divider" />
      <div className="side-section-label">Publish via CI/CD Pipeline</div>
      <p className="side-note">
        AISE pushes the approved generated code to your GitHub repository. The
        repository&rsquo;s GitHub Actions CI/CD workflow then tests and builds it —
        merging the pushed branch (or pushing a <code>v*</code> tag) publishes the release.
      </p>
      {renderPublishForm("scm")}

      <div className="side-divider" />
      <div className="side-section-label">CI/CD Pipeline</div>
      <ol className="pipeline-steps">
        <li>
          <b>Push</b>
          <span>Approved code is pushed to a branch in your repository.</span>
        </li>
        <li>
          <b>CI/CD · GitHub Actions</b>
          <span>Workflow installs dependencies, runs backend tests, builds the frontend, and uploads the artifact.</span>
        </li>
        <li>
          <b>Publish</b>
          <span>Merge the branch or push a <code>v*</code> tag to publish a ZIP release.</span>
        </li>
      </ol>

      {project?.approved && project.generation_status === "ready" && (
        <>
          <div className="side-divider" />
          <div className="side-section-label">Archive</div>
          <a className="button button-secondary full-width" href={`${API_URL}/api/projects/${project.id}/export`}>
            ↓ Download project ZIP
          </a>
        </>
      )}
    </>
  );

  const renderAssistant = () => (
    <>
      <div className="side-section-label">AISE Assistant</div>
      <p className="side-note">
        Local model: <code>{health?.local_model ?? "Ollama model"}</code>. Describe a focused
        change — the generated files (including the UI preview) are updated, then you
        review and approve again before pushing via CI/CD.
      </p>
      <div className="chat-log" role="log" aria-live="polite">
        {chatMessages.length === 0 ? (
          <p className="chat-empty">Try: “Use a dark theme” or “Add a search filter to the main list.”</p>
        ) : (
          chatMessages.map((message, index) => (
            <article className={`chat-message chat-${message.role}`} key={`${index}-${message.role}`}>
              <strong>{message.role === "user" ? "You" : "AISE"}</strong>
              <p>{message.content}</p>
            </article>
          ))
        )}
      </div>
      <form className="chat-form" onSubmit={(event) => void chatChange(event)}>
        <label className="field-label" htmlFor="project-chat">Your change request</label>
        <textarea
          id="project-chat"
          className="chat-input"
          value={chatInput}
          onChange={(event) => setChatInput(event.target.value)}
          placeholder="Describe what you want to change in the project…"
          maxLength={4000}
          rows={4}
          disabled={isBusy || !project || project.generation_status !== "ready"}
        />
        <button
          className="button button-primary full-width"
          type="submit"
          disabled={isBusy || !project || !chatInput.trim() || project.generation_status !== "ready"}
        >
          {busy === "chat" ? "Applying change…" : "Send change"}
        </button>
        <p className="side-note">
          {!project
            ? "Select or create a project first."
            : project.generation_status !== "ready"
              ? "Generate the latest project version before chatting."
              : "Changes are local until you push them via CI/CD."}
        </p>
      </form>
    </>
  );

  const renderLocalAi = () => (
    <>
      <div className="side-section-label">Local AI Studio</div>
      <div className="local-agent-card">
        <div className="local-agent-model">{health?.local_model ?? "Ollama model"}</div>
        <div className={`local-status status-${health?.local_model_status ?? "checking"}`}>
          {health?.local_model_status?.replaceAll("_", " ") ?? "checking"}
        </div>
        <div className={`classifier-status status-${health?.requirement_classifier_status ?? "checking"}`}>
          Requirement classifier: {health?.requirement_classifier_status?.replaceAll("_", " ") ?? "checking"}
        </div>
        <p>
          Your local model handles SRS analysis, generated app UI, backend, and test generation.
          Generation never executes the generated code on this server.
        </p>
        <div className="corpus-count">{corpus?.document_count ?? 0} SRS documents indexed</div>
        <p className="corpus-path">Folder: <code>{corpus?.directory ?? "backend/srs-corpus"}</code></p>
        <button
          className="button button-secondary full-width"
          onClick={() => void indexCorpus()}
          disabled={isBusy || corpus?.status === "indexing"}
          type="button"
        >
          {corpus?.status === "indexing" || busy === "corpus" ? "Indexing corpus…" : "Index local corpus"}
        </button>
        {corpus?.status === "failed" && <p className="corpus-error">{corpus.last_error}</p>}
        {corpus && corpus.skipped_count > 0 && corpus.error_details.length > 0 && (
          <ul className="corpus-errors">
            {corpus.error_details.map((detail) => (
              <li key={detail}>{detail}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="privacy-note">
        <span className="lock-icon">⌑</span>
        <p>SRS documents and model prompts stay on the backend host. AISE does not use online model APIs.</p>
      </div>
    </>
  );

  const renderSidebar = () => {
    if (sideView === "source") return renderSourceControl();
    if (sideView === "assistant") return renderAssistant();
    if (sideView === "ai") return renderLocalAi();
    return renderExplorer();
  };

  const sideViewTitle =
    sideView === "source"
      ? "Source Control"
      : sideView === "assistant"
        ? "Assistant"
        : sideView === "ai"
          ? "Local AI"
          : "Explorer";

  const breadcrumb =
    !project
      ? "AISE › Welcome"
      : editorTab === "preview"
        ? `${project.name} › frontend › preview.html`
        : editorTab === "requirements"
          ? `${project.name} › requirements.json`
          : editorTab === "revisions"
            ? `${project.name} › srs-revisions`
            : `${project.name} › overview`;

  const activityItems: { id: SideView; icon: string; label: string; badge?: number }[] = [
    { id: "explorer", icon: "⧉", label: "Explorer" },
    { id: "source", icon: "⑂", label: "Source Control — push via CI/CD", badge: publishResult ? 1 : undefined },
    { id: "assistant", icon: "✦", label: "AISE Assistant (chat)", badge: chatMessages.length || undefined },
    { id: "ai", icon: "⚙", label: "Local AI Studio" },
  ];

  const editorTabs: { id: EditorTab; label: string; path: string }[] = project
    ? [
        { id: "preview", label: "preview.html", path: "frontend/preview.html" },
        { id: "overview", label: "overview", path: "overview" },
        { id: "requirements", label: "requirements.json", path: "requirements.json" },
        { id: "revisions", label: "SRS revisions", path: "revisions" },
      ]
    : [];

  const renderWelcome = () => (
    <div className="welcome">
      <div className="welcome-mark" aria-hidden="true">&lt;/&gt;</div>
      <h2>Welcome to AISE</h2>
      <p className="welcome-sub">
        Requirements in. A generated application — UI, backend, and tests — out.
        Review the generated app UI, then push it to GitHub through the CI/CD pipeline.
      </p>
      <form className="welcome-upload" onSubmit={(event) => void uploadSrs(event)}>
        <label className="upload-box welcome-upload-box" htmlFor="welcome-srs-file">
          <span className="upload-icon">↑</span>
          <span className="upload-title">{srsFile?.name ?? "Choose an SRS file to get started"}</span>
          <span className="upload-hint">TXT, Markdown, PDF, or DOCX · 10 MB max</span>
          <input
            id="welcome-srs-file"
            type="file"
            accept=".txt,.md,.pdf,.docx"
            onChange={(event: ChangeEvent<HTMLInputElement>) =>
              setSrsFile(event.target.files?.[0] ?? null)
            }
          />
        </label>
        <button className="button button-primary" type="submit" disabled={isBusy}>
          {busy === "upload" ? "Reading requirements…" : "Create project from SRS"}
        </button>
      </form>
      <div className="welcome-steps">
        <div><b>01</b><span>Upload the SRS — requirements are extracted and traced</span></div>
        <div><b>02</b><span>Generate — preview the generated application UI in this editor</span></div>
        <div><b>03</b><span>Review &amp; approve — then push to GitHub via the CI/CD pipeline</span></div>
      </div>
      <p className="welcome-hint">
        Press <kbd>Ctrl/⌘ + P</kbd> to search projects. Use the activity bar on the left to open
        Explorer, Source Control, Assistant, or Local AI.
      </p>
    </div>
  );

  const renderPreview = () => {
    if (!project) return renderWelcome();
    if (project.generation_status === "not_generated") {
      return (
        <div className="editor-empty">
          <FileBadge path="frontend/preview.html" />
          <h3>No generated UI yet</h3>
          <p>
            Generate the project to create this application&rsquo;s interface.
            The generated UI will appear here as <code>frontend/preview.html</code> —
            a live visual preview of the screens built from your SRS.
          </p>
          <button className="button button-primary" onClick={() => void generate()} disabled={isBusy}>
            {busy === "generate" ? "Building your project…" : "▶ Generate project"}
          </button>
        </div>
      );
    }

    const isGenerated = project.preview_mode === "generated";
    return (
      <div className="preview-pane">
        {project.preview_mode === "requirement_storyboard" && (
          <div className="preview-banner">
            <span>
              SRS-driven GUI preview — click modules on the left to switch screens. Connect
              Ollama to refine custom UI layouts and backend logic with the local LLM.
            </span>
            {project.generation_status === "ready" && (
              <button className="button button-secondary button-small" onClick={() => void generate()} disabled={isBusy}>
                Regenerate with Ollama
              </button>
            )}
          </div>
        )}
        <div className="browser-bar">
          <div className="browser-nav" aria-hidden="true">
            <span className="browser-nav-btn browser-nav-disabled">←</span>
            <span className="browser-nav-btn browser-nav-disabled">→</span>
            <button
              type="button"
              className="browser-nav-btn browser-reload"
              title="Reload UI preview"
              aria-label="Reload UI preview"
              onClick={() => setPreviewReload((value) => value + 1)}
            >
              ↻
            </button>
          </div>
          <div className="browser-address" title="Generated application UI">
            <span className="browser-address-text">https://generated-app.preview/{previewSlug}</span>
          </div>
          <div className="device-toggle" role="group" aria-label="Preview device">
            <button
              type="button"
              className={previewDevice === "desktop" ? "device-active" : ""}
              onClick={() => setPreviewDevice("desktop")}
              aria-pressed={previewDevice === "desktop"}
            >
              ▭ Desktop
            </button>
            <button
              type="button"
              className={previewDevice === "mobile" ? "device-active" : ""}
              onClick={() => setPreviewDevice("mobile")}
              aria-pressed={previewDevice === "mobile"}
            >
              ▯ Mobile
            </button>
          </div>
        </div>
        <div className={`preview-stage ${previewDevice === "mobile" ? "preview-stage-mobile" : ""}`}>
          <iframe
            key={`${project.id}-${project.updated_at}-${previewReload}`}
            className="preview-frame"
            src={`${API_URL}/api/projects/${project.id}/preview?updated=${encodeURIComponent(project.updated_at)}&reload=${previewReload}`}
            title={`Generated application UI preview for ${project.name}`}
            sandbox=""
            referrerPolicy="no-referrer"
            loading="lazy"
          />
        </div>
        <div className="preview-footer">
          <span className="preview-badge">
            {isGenerated ? "Generated app UI" : "Starter storyboard"}
          </span>
          <span>
            This is the UI of the application generated from your SRS (<code>frontend/preview.html</code>) ·
            scripts and network access are disabled in the preview.
          </span>
        </div>
      </div>
    );
  };

  const renderOverview = () => {
    if (!project) return renderWelcome();
    return (
      <>
        <div className="project-heading">
          <div>
            <div className="side-section-label">Project Overview</div>
            <h2>{project.name}</h2>
            <p className="project-source">Source: {project.srs_filename}</p>
          </div>
          <span className={`state-pill state-${project.generation_status}`}>
            <i /> {project.generation_status.replaceAll("_", " ")}
          </span>
        </div>

        <div className="stat-grid">
          <div className="stat-card"><span>REQUIREMENTS</span><b>{stats.requirements}</b><small>traced from SRS</small></div>
          <div className="stat-card"><span>PROJECT ASSETS</span><b>{project.generated_file_paths.length}</b><small>{project.generation_mode === "local_agent" ? "created by local agent" : project.generation_mode === "local_template" ? "starter package" : "not generated yet"}</small></div>
          <div className="stat-card"><span>REVISION CHANGES</span><b>{stats.added + stats.changed + stats.removed}</b><small>added, changed, or removed</small></div>
        </div>

        <div className="action-row">
          <button className="button button-primary" onClick={() => void generate()} disabled={isBusy}>
            {busy === "generate" ? "Building your project…" : project.generation_status === "stale" ? "Regenerate project" : "▶ Generate project"}
          </button>
          {project.generated_file_paths.length > 0 && !project.approved && (
            <button className="button button-secondary" onClick={() => void approve()} disabled={isBusy || project.generation_status !== "ready"}>
              Review &amp; approve
            </button>
          )}
          {project.approved && project.generation_status === "ready" && (
            <a className="button button-secondary" href={`${API_URL}/api/projects/${project.id}/export`}>
              ↓ Download ZIP
            </a>
          )}
          {project.approved && <span className="approval-note">✓ Approved for this version</span>}
          <button className="button button-secondary" onClick={() => setEditorTab("preview")}>
            Open UI preview
          </button>
        </div>

        {project.provider_notice && (
          <div className="info-banner">
            <b>Local model note</b>
            <span>{project.provider_notice}</span>
          </div>
        )}
        {project.generation_mode === "local_template" && (
          <div className="info-banner">
            <b>SRS-driven local generation</b>
            <span>A working React/TypeScript frontend, FastAPI CRUD backend, tests, and interactive UI preview were built from your extracted requirements. Start Ollama (<code>{health?.local_model ?? "qwen3.5:4b"}</code>) for LLM-refined domain logic.</span>
          </div>
        )}

        <section className="publish-card">
          <div className="publish-heading">
            <span className="publish-icon" aria-hidden="true">↗</span>
            <div>
              <div className="side-section-label">CI/CD Delivery</div>
              <h3>Publish to GitHub via CI/CD pipeline</h3>
              <p>
                Paste your repository link and push. AISE sends the approved generated code to
                GitHub, where the CI/CD workflow (GitHub Actions) tests and builds it;
                merging the pushed branch — or a <code>v*</code> tag — publishes the release.
              </p>
            </div>
          </div>
          {renderPublishForm("overview")}
        </section>

        {project.generated_file_paths.length > 0 && (
          <div className="content-section">
            <div className="section-heading">
              <div><div className="side-section-label">Your Project Package</div><h3>Built for review and delivery</h3></div>
            </div>
            <ArtifactSummary paths={project.generated_file_paths} />
            <p className="muted small-note">
              Generated code is never run by AISE. Review the package here, check the UI preview,
              and let the repository&rsquo;s CI/CD pipeline test and build it after you push.
            </p>
          </div>
        )}
      </>
    );
  };

  const renderRequirements = () => {
    if (!project) return renderWelcome();
    return (
      <>
        <div className="section-heading">
          <div>
            <div className="side-section-label">Requirement Traceability</div>
            <h3>Requirements <span>{project.requirements.length}</span></h3>
          </div>
        </div>
        <RequirementList requirements={project.requirements} />
      </>
    );
  };

  const renderRevisions = () => {
    if (!project) return renderWelcome();
    return (
      <>
        <div className="section-heading">
          <div><div className="side-section-label">Change Impact</div><h3>Update from a new SRS</h3></div>
        </div>
        <form className="revision-form" onSubmit={(event) => void uploadRevision(event)}>
          <label className="revision-picker" htmlFor="revision-file">
            <span>{revisionFile?.name ?? "Choose revised SRS"}</span>
            <span>TXT · MD · PDF · DOCX</span>
            <input
              id="revision-file"
              type="file"
              accept=".txt,.md,.pdf,.docx"
              onChange={(event: ChangeEvent<HTMLInputElement>) =>
                setRevisionFile(event.target.files?.[0] ?? null)
              }
            />
          </label>
          <button className="button button-secondary" type="submit" disabled={isBusy}>
            {busy === "revision" ? "Comparing…" : "Compare revision"}
          </button>
        </form>
        {project.changes.length > 0 ? (
          <div className="change-summary">
            <div className="change-counts">
              <span className="tag tag-added">{stats.added} added</span>
              <span className="tag tag-changed">{stats.changed} changed</span>
              <span className="tag tag-removed">{stats.removed} removed</span>
            </div>
            <RequirementList requirements={project.changes} showChanges />
          </div>
        ) : (
          <p className="muted">
            Upload a revised SRS to see added, changed, removed, and unchanged requirements —
            and which generated files (including the UI preview) may be affected.
          </p>
        )}
      </>
    );
  };

  const isPreviewTab = !project || editorTab === "preview";

  return (
    <div className="ide">
      <header className="titlebar">
        <button
          type="button"
          className="brand"
          aria-label="AISE home — show welcome"
          onClick={() => {
            setProject(null);
            setPublishResult(null);
            setChatMessages([]);
            setChatInput("");
            setEditorTab("preview");
            setSideView("explorer");
          }}
        >
          <span className="brand-mark">A</span>
          <span className="brand-name">AISE</span>
        </button>
        <nav className="titlebar-menus" aria-hidden="true">
          <span>File</span><span>Edit</span><span>View</span><span>Go</span><span>Run</span>
        </nav>
        <div className="command-center">
          <span className="command-center-icon" aria-hidden="true">⌕</span>
          <input
            id="project-search"
            ref={searchRef}
            value={projectQuery}
            onChange={(event) => {
              setProjectQuery(event.target.value);
              setSideView("explorer");
            }}
            placeholder="AISE: Search projects…"
            aria-label="Search projects"
          />
          <kbd>Ctrl+P</kbd>
        </div>
        <div className="titlebar-right">
          <span className="topbar-status">
            <span className={`status-dot status-${health?.local_model_status ?? "checking"}`} />
            {health?.local_model_status === "ready"
              ? `${health.local_model} ready`
              : health?.local_model_status === "model_missing"
                ? "Local model needs setup"
                : health?.local_model_status === "not_running"
                  ? "Start your local model"
                  : health?.local_model_status === "disabled"
                    ? "Local agent disabled"
                    : "Checking local agent"}
          </span>
          <span className="window-controls" aria-hidden="true">
            <span>─</span><span>▢</span><span>✕</span>
          </span>
        </div>
      </header>

      <div className="workbench">
        <nav className="activitybar" aria-label="Views">
          {activityItems.slice(0, 3).map((item) => (
            <button
              type="button"
              key={item.id}
              className={`activity-btn ${sideView === item.id ? "activity-btn-active" : ""}`}
              title={item.label}
              aria-label={item.label}
              aria-pressed={sideView === item.id}
              onClick={() => setSideView(item.id)}
            >
              <span aria-hidden="true">{item.icon}</span>
              {item.badge ? <span className="activity-badge">{item.badge}</span> : null}
            </button>
          ))}
          <span className="activity-spacer" />
          {activityItems.slice(3).map((item) => (
            <button
              type="button"
              key={item.id}
              className={`activity-btn ${sideView === item.id ? "activity-btn-active" : ""}`}
              title={item.label}
              aria-label={item.label}
              aria-pressed={sideView === item.id}
              onClick={() => setSideView(item.id)}
            >
              <span aria-hidden="true">{item.icon}</span>
              {item.badge ? <span className="activity-badge">{item.badge}</span> : null}
            </button>
          ))}
        </nav>

        <aside className="sidebar" aria-label={`${sideViewTitle} sidebar`}>
          <div className="sidebar-header">
            <span>{sideViewTitle}</span>
            <span className="sidebar-header-actions" aria-hidden="true">···</span>
          </div>
          <div className="sidebar-body">{renderSidebar()}</div>
        </aside>

        <main className="editor-area">
          <div className="editor-tabs-row">
            <div className="editor-tabs" role="tablist" aria-label="Open editors">
              {!project ? (
                <span className="editor-tab editor-tab-active" role="tab" aria-selected="true">
                  <span className="file-badge badge-md" aria-hidden="true">⌂</span>
                  Welcome
                </span>
              ) : (
                editorTabs.map((tab) => (
                  <button
                    type="button"
                    key={tab.id}
                    role="tab"
                    aria-selected={editorTab === tab.id}
                    className={`editor-tab ${editorTab === tab.id ? "editor-tab-active" : ""}`}
                    onClick={() => {
                      setEditorTab(tab.id);
                      setSelectedFile(tab.path);
                    }}
                  >
                    <FileBadge path={tab.path} />
                    {tab.label}
                    {tab.id === "preview" && project.preview_mode === "generated" && (
                      <span className="tab-dot" title="Generated UI preview is up to date" />
                    )}
                  </button>
                ))
              )}
            </div>
            <div className="editor-toolbar">
              <button
                type="button"
                className="toolbar-btn"
                title={panelOpen ? "Hide output panel" : "Show output panel"}
                aria-label={panelOpen ? "Hide output panel" : "Show output panel"}
                aria-pressed={panelOpen}
                onClick={() => setPanelOpen((open) => !open)}
              >
                ▭<span>Panel</span>
              </button>
              {project?.approved && project.generation_status === "ready" && (
                <button
                  type="button"
                  className="toolbar-btn toolbar-btn-primary"
                  title="Open Source Control to push via the CI/CD pipeline"
                  onClick={openSourceControl}
                >
                  ↗ Push via CI/CD
                </button>
              )}
            </div>
          </div>

          <div className="breadcrumbs" aria-label="Breadcrumb">
            {breadcrumb.split(" › ").map((crumb, index, parts) => (
              <span key={`${index}-${crumb}`}>
                {index > 0 && <span className="breadcrumb-sep">›</span>}
                <span className={index === parts.length - 1 ? "breadcrumb-current" : ""}>{crumb}</span>
              </span>
            ))}
            {project && <span className="breadcrumb-path">{selectedFile}</span>}
          </div>

          {(error || notice) && (
            <div className={`alert ${error ? "alert-error" : "alert-success"}`} role="status">
              <span>{error || notice}</span>
              <button aria-label="Dismiss message" onClick={() => { setError(""); setNotice(""); }}>×</button>
            </div>
          )}

          <div className={`editor-content ${isPreviewTab ? "editor-content-preview" : ""}`}>
            {!project
              ? renderWelcome()
              : editorTab === "preview"
                ? renderPreview()
                : editorTab === "requirements"
                  ? renderRequirements()
                  : editorTab === "revisions"
                    ? renderRevisions()
                    : renderOverview()}
          </div>

          {panelOpen && (
            <section className="output-panel" aria-label="Output panel">
              <div className="output-panel-header">
                <span className="output-tab output-tab-active">OUTPUT</span>
                <span className="output-tab">PROBLEMS ({error ? 1 : 0})</span>
                <button
                  type="button"
                  className="output-close"
                  aria-label="Hide output panel"
                  onClick={() => setPanelOpen(false)}
                >
                  ×
                </button>
              </div>
              <pre className="output-log">
                {outputLines.map((line, index) => (
                  <div key={index} className={`output-line output-${line.kind}`}>
                    {line.text}
                  </div>
                ))}
              </pre>
            </section>
          )}
        </main>
      </div>

      <footer className="statusbar">
        <div className="statusbar-left">
          <button
            type="button"
            className="statusbar-item"
            title="Source Control — push to GitHub via the CI/CD pipeline"
            onClick={() => setSideView("source")}
          >
            <span aria-hidden="true">⑂</span> {branchName}
          </button>
          <span className="statusbar-item" title={publishResult ? "Pushed via CI/CD pipeline" : "Not pushed yet"}>
            {busy ? <span className="statusbar-spin">⟳</span> : publishResult ? "✓" : "↑"}
            {busy ? ` ${busy}…` : publishResult ? " Pushed via CI/CD" : " Ready to push via CI/CD"}
          </span>
          <button
            type="button"
            className="statusbar-item"
            title="Open the output panel"
            onClick={() => setPanelOpen(true)}
          >
            ⊘ {error ? 1 : 0} ⚠ 0
          </button>
        </div>
        <div className="statusbar-right">
          <span className="statusbar-item statusbar-hide-sm">{project ? project.id.slice(0, 8) : "no project"}</span>
          <span className="statusbar-item statusbar-hide-sm">{editorTab === "preview" ? "Ln 1, Col 1" : "AISE"}</span>
          <span className="statusbar-item">UTF-8</span>
          <button
            type="button"
            className="statusbar-item"
            title="Local AI Studio"
            onClick={() => setSideView("ai")}
          >
            {health?.local_model_status === "ready" ? "●" : "○"} {health?.local_model ?? "Local model"}
          </button>
          <span className="statusbar-item statusbar-hide-sm">{project?.generation_status.replaceAll("_", " ") ?? "idle"}</span>
        </div>
      </footer>
    </div>
  );
}
