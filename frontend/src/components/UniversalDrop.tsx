import React, { useEffect, useRef, useState } from "react";
import { ClipboardPaste, FileText, Plus, X } from "lucide-react";
import { IS_STATIC_MODE } from "../api/client";
import { TOOLS, type ToolDef } from "../tools/registry";
import { formatBytes } from "./DropZone";

const TYPE_CHIPS = ["PDF", "Word", "Excel", "PowerPoint", "Image", "Video", "Audio", "Text", "CSV", "JSON", "RAR"];

/** Tools that can open these files: every file's extension must be in the tool's accept list. */
export function toolsForFiles(files: File[]): ToolDef[] {
  if (files.length === 0) return [];
  const exts = files.map((f) => "." + (f.name.split(".").pop() || "").toLowerCase());
  return TOOLS.filter((t) => {
    if (IS_STATIC_MODE && t.serverOnly) return false;
    if (files.length > 1 && !t.multiple) return false;
    const accepted = t.accept.toLowerCase().split(",").map((a) => a.trim());
    return exts.every((e) => accepted.includes(e));
  });
}

interface UniversalDropProps {
  onPick: (tool: ToolDef, files: File[]) => void;
}

export const UniversalDrop: React.FC<UniversalDropProps> = ({ onPick }) => {
  const inputRef = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [over, setOver] = useState(false);
  const matches = toolsForFiles(files);

  // Ctrl+V with a copied file (e.g. a screenshot) works like dropping it
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const pasted = Array.from(e.clipboardData?.files || []);
      if (pasted.length) setFiles(pasted);
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, []);

  return (
    <section
      className={`udrop ${over ? "over" : ""}`}
      aria-label="Universal drop"
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (e.dataTransfer.files.length) setFiles(Array.from(e.dataTransfer.files));
      }}
    >
      <span className="udrop-tag">Universal drop</span>
      <input
        ref={inputRef}
        type="file"
        multiple
        hidden
        aria-label="Choose any file"
        onChange={(e) => {
          if (e.target.files?.length) setFiles(Array.from(e.target.files));
          e.target.value = "";
        }}
      />

      {files.length === 0 ? (
        <>
          <div className="udrop-plus" aria-hidden="true">
            <Plus size={28} strokeWidth={2.6} />
          </div>
          <h2>Drop any file</h2>
          <p>We'll show you the tools that can open it.</p>
          <div className="ud-chips" aria-hidden="true">
            {TYPE_CHIPS.map((c) => (
              <span key={c} className="ud-chip">
                {c}
              </span>
            ))}
          </div>
          <div className="ud-actions">
            <button type="button" className="btn btn-primary" onClick={() => inputRef.current?.click()}>
              Choose file
            </button>
            <span className="btn" aria-hidden="true" style={{ cursor: "default" }}>
              <ClipboardPaste size={16} /> Paste <span className="kbd">Ctrl V</span>
            </span>
          </div>
        </>
      ) : (
        <>
          <div className="ud-file">
            <span className="tool-card-icon" aria-hidden="true">
              <FileText size={18} />
            </span>
            <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {files.length === 1 ? files[0].name : `${files.length} files`}
              <span style={{ color: "var(--muted)", fontWeight: 600 }}>
                {" "}
                · {formatBytes(files.reduce((n, f) => n + f.size, 0))}
              </span>
            </span>
            <button type="button" className="search-clear" aria-label="Choose another file" onClick={() => setFiles([])}>
              <X size={16} />
            </button>
          </div>
          {matches.length > 0 ? (
            <>
              <p>What do you want to do with it?</p>
              <div className="ud-tools">
                {matches.map((t) => {
                  const Icon = t.icon;
                  return (
                    <button key={t.id} type="button" className="ud-tool" onClick={() => onPick(t, files)}>
                      <Icon size={16} aria-hidden="true" /> {t.name}
                    </button>
                  );
                })}
              </div>
            </>
          ) : (
            <p>No tool can open this type of file yet. Try another file.</p>
          )}
          <div className="ud-actions">
            <button type="button" className="btn btn-sm" onClick={() => inputRef.current?.click()}>
              Choose another file
            </button>
          </div>
        </>
      )}
    </section>
  );
};
