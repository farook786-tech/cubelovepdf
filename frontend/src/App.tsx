import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, Box, CheckCircle2, ChevronRight, Clock, Download, Home, Menu, Search, X } from "lucide-react";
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
import { UniversalDrop } from "./components/UniversalDrop";
import { CATEGORY_INFO, TOOL_CATEGORIES, TOOLS, type ToolCategory, type ToolDef } from "./tools/registry";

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
  const [expanded, setExpanded] = useState<ToolCategory | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);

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
    const counts: Record<string, number> = {};
    for (const cat of TOOL_CATEGORIES) counts[cat] = 0;
    for (const t of TOOLS) counts[t.category] = (counts[t.category] || 0) + 1;
    return counts;
  }, []);

  const handleFilesSelected = async (list: FileList | File[], tool: ToolDef | null = activeTool) => {
    if (!tool) return;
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
      setFiles((prev) => (tool.multiple ? [...prev, ...uploaded] : uploaded.slice(-1)));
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

  const goHome = () => {
    resetToolWorkspace();
    setActiveTool(null);
    setSearch("");
    setActiveCategory("All");
    setMenuOpen(false);
  };

  const openCategory = (cat: ToolCategory) => {
    resetToolWorkspace();
    setActiveTool(null);
    setSearch("");
    setActiveCategory(cat);
    setMenuOpen(false);
  };

  const openTool = (tool: ToolDef, dropped?: File[]) => {
    if (IS_STATIC_MODE && tool.serverOnly) return;
    resetToolWorkspace();
    setSearch("");
    setActiveCategory(tool.category);
    setActiveTool(tool);
    setMenuOpen(false);
    if (dropped?.length) void handleFilesSelected(dropped, tool);
  };

  // Ctrl+K (Cmd+K on Mac) jumps to search; Esc closes the mobile menu
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setMenuOpen(true);
        searchRef.current?.focus();
        searchRef.current?.select();
      } else if (e.key === "Escape") {
        setMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const query = search.trim();
  const view = query ? "search" : activeTool ? "tool" : activeCategory === "All" ? "home" : "category";
  const currentCat = activeCategory === "All" ? null : activeCategory;

  // The category name only helps in search results; elsewhere cards are already grouped by category
  const toolCard = (tool: ToolDef, showCategory = false) => {
    const Icon = tool.icon;
    const disabledInStatic = IS_STATIC_MODE && tool.serverOnly;
    return (
      <button
        key={tool.id}
        type="button"
        className="tool-card"
        disabled={disabledInStatic}
        style={disabledInStatic ? { opacity: 0.55, cursor: "not-allowed" } : undefined}
        onClick={() => openTool(tool)}
      >
        <div className="tool-card-top">
          <span className="tool-card-icon" aria-hidden="true">
            <Icon size={18} />
          </span>
          <span className="tool-card-name">{tool.name}</span>
        </div>
        <span className="tool-card-desc">{tool.description}</span>
        <span className="tool-card-foot">
          <span>{disabledInStatic ? "Needs the server" : showCategory ? tool.category : ""}</span>
          {!disabledInStatic && (
            <span className="open">
              Open <ArrowRight size={15} aria-hidden="true" />
            </span>
          )}
        </span>
      </button>
    );
  };

  const isWideEditor =
    activeTool?.id === "edit" ||
    activeTool?.id === "edit_text" ||
    activeTool?.id === "crop" ||
    activeTool?.id === "redact";
  const stepReady = activeTool ? files.length >= activeTool.minFiles : false;
  const stepDone = job?.status === "done";

  return (
    <div className="layout">
      {menuOpen && <div className="scrim" onClick={() => setMenuOpen(false)} aria-hidden="true" />}
      <aside className={`sidebar ${menuOpen ? "open" : ""}`} aria-label="Navigation">
        <button type="button" className="brand" onClick={goHome}>
          <span className="brand-mark" aria-hidden="true">
            <Box size={19} strokeWidth={2.4} />
          </span>
          <span className="brand-title">Cube tools</span>
        </button>

        <label className="side-search">
          <Search size={16} aria-hidden="true" color="var(--muted)" />
          <input
            ref={searchRef}
            type="text"
            aria-label="Search tools"
            placeholder="Search tools"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {search ? (
            <button type="button" className="search-clear" aria-label="Clear search" onClick={() => setSearch("")}>
              <X size={15} />
            </button>
          ) : (
            <span className="kbd" aria-hidden="true">
              Ctrl K
            </span>
          )}
        </label>

        <button type="button" className={`side-item ${view === "home" ? "active" : ""}`} onClick={goHome}>
          <Home size={17} aria-hidden="true" />
          <span className="label">Home</span>
        </button>
        <button
          type="button"
          className="side-item"
          onClick={() => {
            setMenuOpen(false);
            document.getElementById("recent")?.scrollIntoView({ behavior: "smooth" });
          }}
        >
          <Clock size={17} aria-hidden="true" />
          <span className="label">Recent work</span>
          {recent.length > 0 && <span className="side-count">{recent.length}</span>}
        </button>

        <div className="side-label">Tools</div>
        <nav aria-label="Tool categories">
          {TOOL_CATEGORIES.map((cat) => {
            const Icon = CATEGORY_INFO[cat].icon;
            const catTools = TOOLS.filter((t) => t.category === cat);
            const open = expanded === cat;
            return (
              <div key={cat}>
                <div className="side-row">
                  <button
                    type="button"
                    className={`side-item ${view === "category" && currentCat === cat ? "active" : ""}`}
                    aria-current={view === "category" && currentCat === cat ? "page" : undefined}
                    onClick={() => openCategory(cat)}
                  >
                    <span className="cat-icon" aria-hidden="true">
                      <Icon size={15} />
                    </span>
                    <span className="label">{cat}</span>
                    <span className="side-count">{categoryCounts[cat] ?? 0}</span>
                  </button>
                  <button
                    type="button"
                    className={`side-toggle ${open ? "open" : ""}`}
                    aria-label={`Show ${cat} tools`}
                    aria-expanded={open}
                    onClick={() => setExpanded(open ? null : cat)}
                  >
                    <ChevronRight size={16} />
                  </button>
                </div>
                {open && (
                  <div className="side-sub">
                    {catTools.slice(0, 5).map((t) => (
                      <button key={t.id} type="button" onClick={() => openTool(t)} disabled={IS_STATIC_MODE && t.serverOnly}>
                        {t.name}
                      </button>
                    ))}
                    <button type="button" className="all" onClick={() => openCategory(cat)}>
                      All {catTools.length} →
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </nav>

        <p className="side-foot">
          {IS_STATIC_MODE
            ? "Processed locally in your browser. No files are uploaded."
            : `Processed on our company server. Files are deleted after ${session.retention_days} days.`}
        </p>
      </aside>

      <div className="main">
        <header className="topbar">
          <button type="button" className="btn btn-sm menu-btn" aria-label="Open menu" onClick={() => setMenuOpen(true)}>
            <Menu size={17} />
          </button>
          <nav className="crumbs" aria-label="You are here">
            {view === "home" ? (
              <span>Home</span>
            ) : (
              <button type="button" onClick={goHome}>
                <Home size={15} aria-hidden="true" /> Home
              </button>
            )}
            {view === "search" && (
              <>
                <span className="sep">/</span>
                <span className="here">Search</span>
              </>
            )}
            {(view === "category" || view === "tool") && currentCat && (
              <>
                <span className="sep">/</span>
                {view === "tool" ? (
                  <button type="button" onClick={() => openCategory(currentCat)}>
                    {currentCat}
                  </button>
                ) : (
                  <span className="here">{currentCat}</span>
                )}
              </>
            )}
            {view === "tool" && activeTool && (
              <>
                <span className="sep">/</span>
                <span className="here">{activeTool.name}</span>
              </>
            )}
          </nav>
          <span className="status-pill">
            <span className="dot" aria-hidden="true" />
            {IS_STATIC_MODE ? "In your browser" : "Company server"}
            <span className="long">· deleted after {session.retention_days} days</span>
          </span>
        </header>

        {view === "home" && (
          <div className="content" key="home">
            <section className="home-hero">
              <div>
                <span className="eyebrow">
                  <Box size={15} aria-hidden="true" /> CUBE team tools
                </span>
                <h1 className="home-title">
                  Cube tools<span className="punct">.</span>
                  <br />
                  <mark>
                    {TOOLS.length} tools<span className="punct">,</span>
                  </mark>
                  <br />
                  one place<span className="punct">.</span>
                </h1>
                <p className="home-sub">
                  PDF, Word, Excel, PowerPoint, images, video and audio.{" "}
                  <strong>
                    {IS_STATIC_MODE ? "Your files never leave this computer." : "Your files stay on our company server"}
                  </strong>
                  {IS_STATIC_MODE ? "" : ` and are deleted after ${session.retention_days} days.`}
                </p>
                <p className="home-note">No sign-up. Pick a tool below, or drop a file in the box.</p>
              </div>
              <UniversalDrop onPick={openTool} />
            </section>

            {TOOL_CATEGORIES.map((cat) => {
              const Icon = CATEGORY_INFO[cat].icon;
              return (
                <section key={cat} aria-label={cat}>
                  <div className="section-head">
                    <h2>
                      <span className="cat-icon" aria-hidden="true">
                        <Icon size={15} />
                      </span>
                      {cat}
                    </h2>
                    <span className="count">{categoryCounts[cat]} tools</span>
                  </div>
                  <div className="tool-grid">{TOOLS.filter((t) => t.category === cat).map((t) => toolCard(t))}</div>
                </section>
              );
            })}
          </div>
        )}

        {view === "category" && currentCat && (
          <div className="content" key={`cat-${currentCat}`}>
            <section className="cat-hero">
              <span className="eyebrow">Category</span>
              <h1>{currentCat}</h1>
              <p>{CATEGORY_INFO[currentCat].blurb}</p>
              <span className="count-pill">{categoryCounts[currentCat]} tools</span>
              <span className="art" aria-hidden="true">
                {(() => {
                  const Art = CATEGORY_INFO[currentCat].icon;
                  return <Art size={190} strokeWidth={1.4} />;
                })()}
              </span>
            </section>
            <div className="section-head">
              <h2>All {currentCat} tools</h2>
            </div>
            <div className="tool-grid">{filteredTools.map((t) => toolCard(t))}</div>
          </div>
        )}

        {view === "search" && (
          <div className="content" key="search">
            <div className="section-head" style={{ marginTop: 0 }}>
              <h2>Results for "{query}"</h2>
              <span className="count">
                {filteredTools.length} {filteredTools.length === 1 ? "tool" : "tools"}
              </span>
            </div>
            {filteredTools.length === 0 ? (
              <div className="empty-state">
                <p style={{ margin: "0 0 10px" }}>No tools match "{query}".</p>
                <button type="button" className="btn btn-sm" onClick={goHome}>
                  Show all tools
                </button>
              </div>
            ) : (
              <div className="tool-grid">{filteredTools.map((t) => toolCard(t, true))}</div>
            )}
          </div>
        )}

        {view === "tool" && activeTool && (
          <div className="content" key={`tool-${activeTool.id}`}>
          <div className="tool-title">
            <span className="tool-card-icon" aria-hidden="true">
              {(() => {
                const Icon = activeTool.icon;
                return <Icon size={24} />;
              })()}
            </span>
            <div>
              <h1>{activeTool.name}</h1>
              <p>{activeTool.description}</p>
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
          </div>
        )}

        <div className="content" id="recent" style={{ paddingTop: 0, animation: "none" }}>
          <RecentWork
            jobs={recent}
            onDelete={async (id) => {
              await deleteJob(id);
              refreshRecent();
            }}
          />
        </div>
      </div>
    </div>
  );
}

export default App;
