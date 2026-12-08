import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Download, FileText, X } from "lucide-react";
import {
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
import { RecentWork } from "./components/RecentWork";
import { ToolOptions } from "./components/ToolOptions";
import { TOOL_CATEGORIES, TOOLS, type ToolDef } from "./tools/registry";

export function App() {
  const [session, setSession] = useState<SessionInfo>({ max_file_size_mb: 100, retention_days: 5 });
  const [search, setSearch] = useState("");
  const [activeTool, setActiveTool] = useState<ToolDef | null>(null);
  const [files, setFiles] = useState<UploadedFile[]>([]);
  const [options, setOptions] = useState<Record<string, unknown>>({});
  const [uploading, setUploading] = useState(false);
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
  };

  const filteredTools = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return TOOLS;
    return TOOLS.filter(
      (t) =>
        t.name.toLowerCase().includes(q) ||
        t.description.toLowerCase().includes(q) ||
        t.category.toLowerCase().includes(q)
    );
  }, [search]);

  const handleFilesSelected = async (list: FileList) => {
    if (!activeTool) return;
    setError("");
    setUploading(true);
    try {
      const incoming = Array.from(list);
      const uploaded: UploadedFile[] = [];
      for (const f of incoming) {
        const res = await uploadFile(f);
        uploaded.push(res);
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
          setJob((prev) => (prev ? { ...prev, ...ev } as JobRecord : null));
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
          <FileText size={26} color="var(--primary)" aria-hidden="true" />
          <span className="brand-title">cubelovepdf</span>
          <span className="brand-badge">Self-Hosted</span>
        </button>
        <div className="topbar-actions">
          {activeTool && (
            <button
              type="button"
              className="btn"
              onClick={() => {
                resetToolWorkspace();
                setActiveTool(null);
              }}
            >
              <ArrowLeft size={16} aria-hidden="true" /> All tools
            </button>
          )}
        </div>
      </header>

      <div className="notice-bar">
        <span>
          Files are uploaded and processed on our company server and automatically deleted after{" "}
          {session.retention_days} days.
        </span>
        <span>No sign-up required · Browser-isolated</span>
      </div>

      {!activeTool ? (
        <main>
          <div className="search-wrap">
            <input
              type="search"
              className="search-input"
              aria-label="Search tools"
              placeholder="Search tools (e.g. merge, compress, OCR, redact)..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>

          {TOOL_CATEGORIES.map((cat) => {
            const items = filteredTools.filter((t) => t.category === cat);
            if (items.length === 0) return null;
            return (
              <section key={cat} className="category-section">
                <h2 className="category-title">{cat}</h2>
                <div className="tool-grid">
                  {items.map((tool) => (
                    <button
                      key={tool.id}
                      type="button"
                      className="tool-card"
                      onClick={() => {
                        resetToolWorkspace();
                        setActiveTool(tool);
                      }}
                    >
                      <span className="tool-card-name">{tool.name}</span>
                      <span className="tool-card-desc">{tool.description}</span>
                    </button>
                  ))}
                </div>
              </section>
            );
          })}
        </main>
      ) : (
        <main className="workspace-card">
          <h1 style={{ margin: "0 0 6px", fontSize: "1.4rem" }}>{activeTool.name}</h1>
          <p style={{ margin: "0 0 18px", color: "var(--muted)" }}>{activeTool.description}</p>

          <DropZone
            accept={activeTool.accept}
            multiple={activeTool.multiple}
            files={files}
            uploading={uploading}
            maxFileSizeMb={session.max_file_size_mb}
            allowReorder={activeTool.id === "merge" || activeTool.id === "jpg_to_pdf"}
            onFilesSelected={handleFilesSelected}
            onReorder={handleReorder}
            onRemove={(id) => setFiles((prev) => prev.filter((f) => f.id !== id))}
            onRemoveAll={() => setFiles([])}
          />

          {files.length > 0 && (
            <ToolOptions
              toolId={activeTool.id}
              files={files}
              options={options}
              setOptions={setOptions}
            />
          )}

          {error && <div className="error-box" role="alert">{error}</div>}

          <div style={{ marginTop: 18, display: "flex", gap: 10, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-primary"
              disabled={uploading || files.length < activeTool.minFiles || job?.status === "processing"}
              onClick={handleStartJob}
            >
              Process {activeTool.name}
            </button>
          </div>

          {job && (job.status === "queued" || job.status === "processing") && (
            <div className="progress-box" aria-live="polite">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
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
              <div>
                <strong>Done!</strong>{" "}
                {typeof job.result_meta?.before_bytes === "number" &&
                  typeof job.result_meta?.after_bytes === "number" && (
                    <span>
                      ({formatBytes(job.result_meta.before_bytes)} →{" "}
                      {formatBytes(job.result_meta.after_bytes)})
                    </span>
                  )}
                {typeof job.result_meta?.warning === "string" && (
                  <div className="warning-box">{job.result_meta.warning}</div>
                )}
                {downloadStarted && !stayHere && (
                  <div style={{ fontSize: "0.85rem", color: "var(--muted)", marginTop: 4 }}>
                    Resetting to a fresh screen in 5 seconds...
                  </div>
                )}
              </div>
              <div style={{ display: "flex", gap: 8 }}>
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
