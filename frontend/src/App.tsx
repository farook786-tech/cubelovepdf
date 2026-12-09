import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, CheckCircle2, Clock, Download, FileText, Search, ShieldCheck, Sparkles, X } from "lucide-react";
import {
  IS_STATIC_MODE,
  cancelJob,
  createJob,
  deleteJob,
  downloadUrl,
  getRecentJobs,
  initSession,
  subscribeJobEvents,
  uploadFile,
  type JobRecord,
  type SessionInfo,
  type UploadedFile,
} from "./api/client";
import { DropZone, formatBytes } from "./components/DropZone";
import { ComparisonSlider } from "./components/ComparisonSlider";
import { PdfPreview } from "./components/PdfPreview";
import { RecentWork } from "./components/RecentWork";
import { ToolOptionsFields, ToolWorkspacePreview } from "./components/ToolOptions";
import { TOOL_CATEGORIES, TOOLS, type ToolCategory, type ToolDef } from "./tools/registry";

const HeroIllustration = () => (
  <svg width="240" height="150" viewBox="0 0 240 150" fill="none" aria-hidden="true">
    <rect x="28" y="24" width="96" height="114" rx="12" fill="#FFFFFF" stroke="#CBD5E1" strokeWidth="2" />
    <rect x="44" y="42" width="44" height="8" rx="4" fill="#DBEAFE" />
    <rect x="44" y="58" width="64" height="6" rx="3" fill="#E2E8F0" />
    <rect x="44" y="70" width="56" height="6" rx="3" fill="#E2E8F0" />
    <rect x="44" y="88" width="64" height="32" rx="6" fill="#F1F5F9" />
    <rect x="116" y="14" width="96" height="114" rx="12" fill="#FFFFFF" stroke="#2563EB" strokeWidth="2" />
    <rect x="132" y="34" width="48" height="10" rx="5" fill="#2563EB" />
    <rect x="132" y="54" width="64" height="6" rx="3" fill="#CBD5E1" />
    <rect x="132" y="66" width="52" height="6" rx="3" fill="#CBD5E1" />
    <circle cx="182" cy="100" r="16" fill="#EFF6FF" stroke="#2563EB" strokeWidth="2" />
    <path d="M175 100L180 105L190 95" stroke="#2563EB" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

export function App() {
  const [session, setSession] = useState<SessionInfo>({ max_file_size_mb: 100, retention_days: 5 });
  const [search, setSearch] = useState("");
  const [activeCategory, setActiveCategory] = useState<"All" | ToolCategory>("All");
  const [activeTool, setActiveTool] = useState<ToolDef | null>(null);
  const [files, setFiles] = useState<UploadedFile[]>([]);
  const [options, setOptions] = useState<Record<string, unknown>>({});
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [error, setError] = useState("");
  const [job, setJob] = useState<JobRecord | null>(null);
  const [recent, setRecent] = useState<JobRecord[]>([]);
  const [stayHere, setStayHere] = useState(false);
  const [downloadStarted, setDownloadStarted] = useState(false);

  const resetTimerRef = useRef<number | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);

  const refreshRecent = async () => {
    try {
      const list = await getRecentJobs();
      setRecent(list);
    } catch {
      // Ignore transient errors on initial load
    }
  };

  useEffect(() => {
    initSession()
      .then((info) => {
        setSession(info);
        return refreshRecent();
      })
      .catch(() => {});
    return () => {
      unsubRef.current?.();
      if (resetTimerRef.current) window.clearTimeout(resetTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (downloadStarted && !stayHere && job?.status === "done" && job.result_file_id) {
      resetTimerRef.current = window.setTimeout(() => {
        resetToolWorkspace();
      }, 5000);
      return () => {
        if (resetTimerRef.current) window.clearTimeout(resetTimerRef.current);
      };
    }
  }, [downloadStarted, stayHere, job]);

  const resetToolWorkspace = () => {
    unsubRef.current?.();
    if (resetTimerRef.current) window.clearTimeout(resetTimerRef.current);
    setFiles([]);
    setOptions({});
    setJob(null);
    setError("");
    setStayHere(false);
    setDownloadStarted(false);
    setUploadProgress(0);
  };

  const filteredTools = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = TOOLS.filter((t) => {
      if (!q && activeCategory !== "All" && t.category !== activeCategory) return false;
      if (!q) return true;
      return (
        t.name.toLowerCase().includes(q) ||
        t.id.toLowerCase().includes(q) ||
        t.description.toLowerCase().includes(q)
      );
    });
    if (!q) return list;
    return [...list].sort((a, b) => {
      const aName = a.name.toLowerCase().includes(q) ? 0 : 1;
      const bName = b.name.toLowerCase().includes(q) ? 0 : 1;
      return aName - bName;
    });
  }, [search, activeCategory]);

  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { All: TOOLS.length };
    for (const cat of TOOL_CATEGORIES) counts[cat] = 0;
    for (const t of TOOLS) counts[t.category] = (counts[t.category] || 0) + 1;
    return counts;
  }, []);

  const handleFilesSelected = async (list: FileList) => {
    if (!activeTool) return;
    setError("");
    setUploading(true);
    setUploadProgress(0);
    try {
      const incoming = Array.from(list);
      const uploaded: UploadedFile[] = [];
      for (let i = 0; i < incoming.length; i++) {
        const res = await uploadFile(incoming[i]);
        uploaded.push(res);
        setUploadProgress(Math.round(((i + 1) / incoming.length) * 100));
      }
      setFiles((prev) => (activeTool.multiple ? [...prev, ...uploaded] : uploaded.slice(-1)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  const handleReorder = (fromIdx: number, toIdx: number) => {
    setFiles((prev) => {
      const next = [...prev];
      const [item] = next.splice(fromIdx, 1);
      next.splice(toIdx, 0, item);
      return next;
    });
  };

  const handleStartJob = async () => {
    if (!activeTool) return;
    setError("");
    setDownloadStarted(false);
    setStayHere(false);
    try {
      const created = await createJob(
        activeTool.id,
        files.map((f) => f.id),
        options
      );
      setJob(created);
      unsubRef.current?.();
      unsubRef.current = subscribeJobEvents(
        created.id,
        (ev) => {
          setJob((prev) => (prev ? ({ ...prev, ...ev } as JobRecord) : null));
          if (ev.status === "done" || ev.status === "failed" || ev.status === "cancelled") {
            refreshRecent();
          }
        },
        () => {}
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start job");
    }
  };

  const handleCancel = async () => {
    if (!job) return;
    try {
      await cancelJob(job.id);
      setJob((prev) => (prev ? { ...prev, status: "cancelled", message: "Cancelled" } : null));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Cancel failed");
    }
  };

  const isWideEditor =
    activeTool?.id === "edit" ||
    activeTool?.id === "edit_text" ||
    activeTool?.id === "crop" ||
    activeTool?.id === "redact";
  const stepReady = activeTool ? files.length >= activeTool.minFiles : false;
  const stepDone = job?.status === "done";

  return (
    <div className="app-shell">
      <header className="topbar">
        <button
          type="button"
          className="brand"
          onClick={() => {
            resetToolWorkspace();
            setActiveTool(null);
          }}
        >
          <span className="brand-mark" aria-hidden="true">
            <FileText size={19} />
          </span>
          <span className="brand-title">Cube tools</span>
          <span className="brand-pill">{IS_STATIC_MODE ? "Browser-Only" : "Self-Hosted"}</span>
        </button>

        <div className="topbar-meta">
          <span>
            {IS_STATIC_MODE
              ? "Processed locally in your browser · No files uploaded"
              : `Processed on our company server · Auto-deleted in ${session.retention_days} days`}
          </span>
          {activeTool && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                resetToolWorkspace();
                setActiveTool(null);
              }}
            >
              <ArrowLeft size={15} aria-hidden="true" /> All tools
            </button>
          )}
        </div>
      </header>

      {!activeTool ? (
        <main>
          <section className="hero-banner">
            <div>
              <h1 className="home-headline">Fast, private document tools on your server</h1>
              <p className="home-sub">
                Merge, split, compress, convert, OCR, edit, and redact PDFs and office files without
                accounts or external uploads.
              </p>
              <div className="hero-pills">
                <span className="hero-pill">
                  <Sparkles size={14} color="var(--accent)" aria-hidden="true" /> 90 Document, Media &amp; Data Tools
                </span>
                <span className="hero-pill">
                  <ShieldCheck size={14} color="var(--accent)" aria-hidden="true" /> Isolated Browser Sessions
                </span>
                <span className="hero-pill">
                  <Clock size={14} color="var(--accent)" aria-hidden="true" /> {session.retention_days}-Day Auto Cleanup
                </span>
              </div>
            </div>
            <div className="hero-art">
              <HeroIllustration />
            </div>
          </section>

          <div className="home-layout">
            <aside className="category-sidebar" role="tablist" aria-label="Tool categories">
              <div className="sidebar-title">Categories</div>
              {(["All", ...TOOL_CATEGORIES] as const).map((cat) => (
                <button
                  key={cat}
                  type="button"
                  role="tab"
                  aria-selected={!search.trim() && activeCategory === cat}
                  className={`sidebar-btn ${!search.trim() && activeCategory === cat ? "active" : ""}`}
                  onClick={() => {
                    setSearch("");
                    setActiveCategory(cat);
                  }}
                >
                  <span>{cat}</span>
                  <span className="sidebar-count">{categoryCounts[cat] ?? 0}</span>
                </button>
              ))}
            </aside>

            <div className="home-main">
              <div className="home-controls">
                <div className="search-box">
                  <Search size={17} className="search-icon" aria-hidden="true" />
                  <input
                    type="text"
                    className="search-input"
                    aria-label="Search tools"
                    placeholder="Search tools (e.g. merge, compress, OCR, edit)..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  {search && (
                    <button
                      type="button"
                      className="search-clear"
                      aria-label="Clear search"
                      onClick={() => setSearch("")}
                    >
                      <X size={15} />
                    </button>
                  )}
                </div>
                <span className="results-count">
                  Showing {filteredTools.length} {filteredTools.length === 1 ? "tool" : "tools"}
                </span>
              </div>

              {filteredTools.length === 0 ? (
                <div className="empty-state">
                  <p style={{ margin: "0 0 10px" }}>No tools match "{search}".</p>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setSearch("");
                      setActiveCategory("All");
                    }}
                  >
                    Show all tools
                  </button>
                </div>
              ) : (
                <div className="tool-grid">
                  {filteredTools.map((tool) => {
                    const Icon = tool.icon;
                    const disabledInStatic = IS_STATIC_MODE && tool.serverOnly;
                    return (
                      <button
                        key={tool.id}
                        type="button"
                        className="tool-card"
                        disabled={disabledInStatic}
                        style={disabledInStatic ? { opacity: 0.55, cursor: "not-allowed" } : undefined}
                        onClick={() => {
                          if (disabledInStatic) return;
                          resetToolWorkspace();
                          setActiveTool(tool);
                        }}
                      >
                        <div className="tool-card-top">
                          <span className="tool-card-icon" aria-hidden="true">
                            <Icon size={21} />
                          </span>
                          <span className="tool-card-cat">
                            {disabledInStatic ? "Server Only" : tool.category.split(" ")[0]}
                          </span>
                        </div>
                        <span className="tool-card-name">{tool.name}</span>
                        <span className="tool-card-desc">{tool.description}</span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </main>
      ) : (
        <main>
          <div className="tool-header">
            <div>
              <h1 style={{ margin: "0 0 4px", fontSize: "1.5rem" }}>{activeTool.name}</h1>
              <p style={{ margin: 0, color: "var(--text-secondary)", fontSize: "0.94rem" }}>
                {activeTool.description}
              </p>
            </div>
          </div>

          <div className="tool-stepper" aria-label="Workflow steps">
            <span className={`step-chip ${stepReady ? "done" : "active"}`}>1. Upload files</span>
            <span className={`step-chip ${stepDone ? "done" : stepReady ? "active" : ""}`}>
              2. Arrange &amp; options
            </span>
            <span className={`step-chip ${stepDone ? "done" : ""}`}>3. Download result</span>
          </div>

          <div className={`tool-layout ${isWideEditor ? "wide-editor" : ""}`}>
            <section className="panel" aria-label="Files and preview">
              <DropZone
                accept={activeTool.accept}
                multiple={activeTool.multiple}
                files={files}
                uploading={uploading}
                uploadProgress={uploadProgress}
                maxFileSizeMb={session.max_file_size_mb}
                allowReorder={activeTool.id === "merge" || activeTool.id === "jpg_to_pdf"}
                onFilesSelected={handleFilesSelected}
                onReorder={handleReorder}
                onRemove={(id) => setFiles((prev) => prev.filter((f) => f.id !== id))}
                onRemoveAll={() => setFiles([])}
              />

              {files.length > 0 && (
                <ToolWorkspacePreview
                  toolId={activeTool.id}
                  files={files}
                  options={options}
                  setOptions={setOptions}
                  onSwitchTool={(tid) => {
                    const target = TOOLS.find((t) => t.id === tid);
                    if (target) {
                      setJob(null);
                      setError("");
                      setOptions({});
                      setActiveTool(target);
                    }
                  }}
                />
              )}

              {activeTool.id === "edit_text" &&
                job?.status === "done" &&
                job.result_file_id &&
                files[0] && (
                  <div style={{ marginTop: 22 }}>
                    <strong style={{ fontSize: "0.95rem" }}>
                      Side-by-side Preview (Original vs. Rendered Output PDF)
                    </strong>
                    <div
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))",
                        gap: 16,
                        marginTop: 10,
                      }}
                    >
                      <div className="panel" style={{ padding: 12 }}>
                        <div style={{ fontWeight: 600, fontSize: "0.86rem", marginBottom: 6 }}>
                          Original PDF
                        </div>
                        <PdfPreview fileId={files[0].id} />
                      </div>
                      <div className="panel" style={{ padding: 12, borderColor: "var(--accent)" }}>
                        <div style={{ fontWeight: 600, fontSize: "0.86rem", marginBottom: 6, color: "var(--accent)" }}>
                          Edited Output PDF
                        </div>
                        <PdfPreview fileId={job.result_file_id} />
                      </div>
                    </div>
                  </div>
                )}

              {activeTool.id === "upscale" &&
                job?.status === "done" &&
                job.result_file_id &&
                files.length === 1 && (
                  <ComparisonSlider
                    beforeFileId={String(job.result_meta?.preview_before_id || files[0].id)}
                    afterFileId={String(job.result_meta?.preview_after_id || job.result_file_id)}
                    beforeWidth={job.result_meta?.before_width as number | undefined}
                    beforeHeight={job.result_meta?.before_height as number | undefined}
                    afterWidth={job.result_meta?.after_width as number | undefined}
                    afterHeight={job.result_meta?.after_height as number | undefined}
                    beforeBytes={job.result_meta?.before_bytes as number | undefined}
                    afterBytes={job.result_meta?.after_bytes as number | undefined}
                  />
                )}
            </section>

            <aside className="panel options-sidebar" aria-label="Options and actions">
              <h2 style={{ margin: "0 0 12px", fontSize: "1.02rem" }}>Options</h2>

              <ToolOptionsFields
                toolId={activeTool.id}
                files={files}
                options={options}
                setOptions={setOptions}
              />

              {error && (
                <div className="error-box" role="alert">
                  {error}
                </div>
              )}

              <button
                type="button"
                className="btn btn-primary btn-lg"
                disabled={
                  uploading ||
                  files.length < activeTool.minFiles ||
                  job?.status === "processing"
                }
                onClick={handleStartJob}
              >
                {activeTool.name}
              </button>

              {job && (job.status === "queued" || job.status === "processing") && (
                <div className="status-box" aria-live="polite">
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.88rem" }}>
                    <strong>{job.message || "Processing..."}</strong>
                    <span>{job.progress}%</span>
                  </div>
                  <div className="progress-track">
                    <div className="progress-fill" style={{ width: `${job.progress}%` }} />
                  </div>
                  <button type="button" className="btn btn-sm btn-danger" onClick={handleCancel}>
                    <X size={14} aria-hidden="true" /> Cancel
                  </button>
                </div>
              )}

              {job && job.status === "failed" && (
                <div className="error-box" role="alert">
                  {job.message || "Processing failed."}
                </div>
              )}

              {job && job.status === "done" && job.result_file_id && (
                <div className="done-box" aria-live="polite">
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <CheckCircle2 size={20} color="var(--success)" aria-hidden="true" />
                    <div>
                      <strong>Done!</strong>{" "}
                      {typeof job.result_meta?.before_bytes === "number" &&
                        typeof job.result_meta?.after_bytes === "number" && (
                          <span>
                            ({formatBytes(job.result_meta.before_bytes)} →{" "}
                            {formatBytes(job.result_meta.after_bytes)})
                          </span>
                        )}
                    </div>
                  </div>
                  {typeof job.result_meta?.warning === "string" && (
                    <div className="warning-box" style={{ marginTop: 0 }}>
                      {job.result_meta.warning}
                    </div>
                  )}
                  {downloadStarted && !stayHere && (
                    <div style={{ fontSize: "0.84rem", color: "var(--text-secondary)" }}>
                      Resetting to a fresh screen in 5 seconds...
                    </div>
                  )}
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <a
                      className="btn btn-primary"
                      href={downloadUrl(job.result_file_id)}
                      download
                      onClick={() => setDownloadStarted(true)}
                    >
                      <Download size={16} aria-hidden="true" /> Download all
                    </a>
                    {downloadStarted && !stayHere && (
                      <button type="button" className="btn" onClick={() => setStayHere(true)}>
                        Stay here
                      </button>
                    )}
                  </div>
                </div>
              )}
            </aside>
          </div>
        </main>
      )}

      <RecentWork
        jobs={recent}
        onDelete={async (id) => {
          await deleteJob(id);
          refreshRecent();
        }}
      />
    </div>
  );
}

export default App;
