import React from "react";
import { Download, Trash2 } from "lucide-react";
import { downloadUrl, type JobRecord } from "../api/client";
import { formatBytes } from "./DropZone";

interface RecentWorkProps {
  jobs: JobRecord[];
  onDelete: (jobId: string) => void;
}

export const RecentWork: React.FC<RecentWorkProps> = ({ jobs, onDelete }) => {
  return (
    <section className="recent-panel" aria-label="Recent work">
      <h2 style={{ margin: "0 0 12px", fontSize: "1.05rem" }}>Recent work (last 5 days)</h2>
      {jobs.length === 0 ? (
        <p style={{ margin: 0, color: "var(--muted)", fontSize: "0.9rem" }}>
          No recent jobs in this browser yet.
        </p>
      ) : (
        <ul className="file-list" style={{ margin: 0 }}>
          {jobs.map((job) => (
            <li key={job.id} className="file-item">
              <div className="file-item-meta">
                <div className="file-item-name">
                  {job.tool.replace(/_/g, " ")} — {job.result_name || job.status}
                </div>
                <div className="file-item-sub">
                  {job.result_size ? `${formatBytes(job.result_size)} · ` : ""}
                  Status: {job.status} · Expires {new Date(job.expires_at).toLocaleDateString()}
                </div>
              </div>
              <div style={{ display: "flex", gap: 8 }}>
                {job.status === "done" && job.result_file_id && (
                  <a
                    className="btn btn-sm btn-primary"
                    href={downloadUrl(job.result_file_id)}
                    download={job.result_name || undefined}
                  >
                    <Download size={14} aria-hidden="true" /> Download
                  </a>
                )}
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  aria-label="Delete job"
                  onClick={() => onDelete(job.id)}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
