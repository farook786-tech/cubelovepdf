import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { ArrowLeft, ArrowRight, FileText, Trash2, UploadCloud } from "lucide-react";
import { previewUrl, type UploadedFile } from "../api/client";

interface DropZoneProps {
  accept: string;
  multiple: boolean;
  files: UploadedFile[];
  uploading: boolean;
  uploadProgress?: number;
  maxFileSizeMb: number;
  allowReorder?: boolean;
  onFilesSelected: (files: FileList) => void;
  onReorder?: (fromIdx: number, toIdx: number) => void;
  onRemove: (id: string) => void;
  onRemoveAll: () => void;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

const FileThumbnail: React.FC<{ file: UploadedFile; index: number }> = ({ file, index }) => {
  const [thumbUrl, setThumbUrl] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (file.mime_type.startsWith("image/")) {
      setThumbUrl(previewUrl(file.id));
      return;
    }
    if (file.mime_type !== "application/pdf") return;

    pdfjsLib
      .getDocument({ url: previewUrl(file.id), withCredentials: true })
      .promise.then((doc) => doc.getPage(1))
      .then((page) => {
        if (cancelled) return;
        const viewport = page.getViewport({ scale: 0.45 });
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.floor(viewport.width));
        canvas.height = Math.max(1, Math.floor(viewport.height));
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        return page.render({ canvasContext: ctx, viewport }).promise.then(() => {
          if (!cancelled) setThumbUrl(canvas.toDataURL("image/png"));
        });
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [file.id, file.mime_type]);

  return (
    <div className="file-thumb-box" aria-hidden="true">
      <span className="file-order-badge">#{index + 1}</span>
      {thumbUrl ? <img src={thumbUrl} alt="" /> : <FileText size={38} />}
    </div>
  );
};

export const DropZone: React.FC<DropZoneProps> = ({
  accept,
  multiple,
  files,
  uploading,
  uploadProgress = 0,
  maxFileSizeMb,
  allowReorder = false,
  onFilesSelected,
  onReorder,
  onRemove,
  onRemoveAll,
}) => {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [dragIdx, setDragIdx] = useState<number | null>(null);

  const openPicker = () => inputRef.current?.click();

  return (
    <div>
      <div
        role="button"
        tabIndex={0}
        aria-label="Upload files"
        className={`drop-zone ${dragOver ? "active" : ""}`}
        onClick={openPicker}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            openPicker();
          }
        }}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragOver(false);
          if (e.dataTransfer.files.length > 0) {
            onFilesSelected(e.dataTransfer.files);
          }
        }}
      >
        <div
          style={{
            width: 56,
            height: 56,
            margin: "0 auto 12px",
            borderRadius: 14,
            background: "#ffffff",
            border: "1px solid var(--border)",
            color: "var(--accent)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            boxShadow: "var(--shadow-sm)",
          }}
          aria-hidden="true"
        >
          <UploadCloud size={26} />
        </div>
        <p style={{ margin: "0 0 6px", fontWeight: 600, fontSize: "1.04rem" }}>
          {uploading ? "Uploading to server..." : "Drop files here or click to browse"}
        </p>
        <p style={{ margin: "0 0 14px", fontSize: "0.85rem", color: "var(--muted)" }}>
          Accepted: {accept} · Max {maxFileSizeMb} MB per file
        </p>
        <span className="btn btn-sm btn-primary" aria-hidden="true">
          Choose {multiple ? "files" : "file"}
        </span>
        <input
          ref={inputRef}
          type="file"
          accept={accept}
          multiple={multiple}
          style={{ display: "none" }}
          onChange={(e) => {
            if (e.target.files && e.target.files.length > 0) {
              onFilesSelected(e.target.files);
              e.target.value = "";
            }
          }}
        />
      </div>

      {uploading && (
        <div className="status-box" aria-live="polite">
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.86rem" }}>
            <strong>Uploading file(s)...</strong>
            <span>{uploadProgress}%</span>
          </div>
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${uploadProgress}%` }} />
          </div>
        </div>
      )}

      {files.length > 0 ? (
        <div style={{ marginTop: 20 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong style={{ fontSize: "0.94rem" }}>Selected files ({files.length})</strong>
            <button type="button" className="btn btn-sm btn-danger" onClick={onRemoveAll}>
              <Trash2 size={14} aria-hidden="true" /> Remove all
            </button>
          </div>
          <div className="file-cards">
            {files.map((f, idx) => (
              <div
                key={f.id}
                className="file-card"
                draggable={allowReorder}
                onDragStart={() => setDragIdx(idx)}
                onDragOver={(e) => {
                  if (allowReorder) e.preventDefault();
                }}
                onDrop={() => {
                  if (allowReorder && dragIdx !== null && dragIdx !== idx && onReorder) {
                    onReorder(dragIdx, idx);
                  }
                  setDragIdx(null);
                }}
              >
                <FileThumbnail file={f} index={idx} />
                <div className="file-card-body">
                  <div className="file-card-name" title={f.display_name}>
                    {f.display_name}
                  </div>
                  <div className="file-card-meta">
                    {formatBytes(f.size_bytes)} · Exp {new Date(f.expires_at).toLocaleDateString()}
                  </div>
                </div>
                <div className="file-card-actions">
                  {allowReorder && onReorder ? (
                    <div style={{ display: "flex", gap: 4 }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        aria-label={`Move ${f.display_name} left`}
                        disabled={idx === 0}
                        onClick={() => onReorder(idx, idx - 1)}
                      >
                        <ArrowLeft size={13} />
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        aria-label={`Move ${f.display_name} right`}
                        disabled={idx === files.length - 1}
                        onClick={() => onReorder(idx, idx + 1)}
                      >
                        <ArrowRight size={13} />
                      </button>
                    </div>
                  ) : (
                    <span />
                  )}
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    aria-label={`Remove ${f.display_name}`}
                    onClick={() => onRemove(f.id)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : (
        !uploading && (
          <div className="empty-state" style={{ marginTop: 14 }}>
            No files selected yet. Drop files above to get started.
          </div>
        )
      )}
    </div>
  );
};
