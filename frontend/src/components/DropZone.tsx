import React, { useRef, useState } from "react";
import { ArrowDown, ArrowUp, Trash2, Upload } from "lucide-react";
import type { UploadedFile } from "../api/client";

interface DropZoneProps {
  accept: string;
  multiple: boolean;
  files: UploadedFile[];
  uploading: boolean;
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

export const DropZone: React.FC<DropZoneProps> = ({
  accept,
  multiple,
  files,
  uploading,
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
        <Upload size={32} aria-hidden="true" />
        <p style={{ margin: "10px 0 4px", fontWeight: 600 }}>
          {uploading ? "Uploading to server..." : "Drop files here or click to browse"}
        </p>
        <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--muted)" }}>
          Accepted: {accept} · Max {maxFileSizeMb} MB per file
        </p>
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

      {files.length > 0 && (
        <div style={{ marginTop: 16 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <strong>Selected files ({files.length})</strong>
            <button type="button" className="btn btn-sm btn-danger" onClick={onRemoveAll}>
              <Trash2 size={14} aria-hidden="true" /> Remove all
            </button>
          </div>
          <ul className="file-list">
            {files.map((f, idx) => (
              <li
                key={f.id}
                className="file-item"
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
                <div className="file-item-meta">
                  <div className="file-item-name">{f.display_name}</div>
                  <div className="file-item-sub">
                    {formatBytes(f.size_bytes)} · Expires {new Date(f.expires_at).toLocaleDateString()}
                  </div>
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  {allowReorder && onReorder && (
                    <>
                      <button
                        type="button"
                        className="btn btn-sm"
                        aria-label={`Move ${f.display_name} up`}
                        disabled={idx === 0}
                        onClick={() => onReorder(idx, idx - 1)}
                      >
                        <ArrowUp size={14} />
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        aria-label={`Move ${f.display_name} down`}
                        disabled={idx === files.length - 1}
                        onClick={() => onReorder(idx, idx + 1)}
                      >
                        <ArrowDown size={14} />
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    aria-label={`Remove ${f.display_name}`}
                    onClick={() => onRemove(f.id)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
};
