import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { Move, Plus, Redo2, Trash2, Undo2 } from "lucide-react";
import { fetchPdfTextBlocks, previewUrl, type PdfTextInspection, type TextBlock } from "../api/client";

export interface TextEditOp {
  id: string;
  page: number;
  old_text: string;
  new_text: string;
  orig_x: number;
  orig_y: number;
  orig_width: number;
  orig_height: number;
  new_x: number;
  new_y: number;
  size: number;
  color: string;
  fontname: string;
  bold: boolean;
  italic: boolean;
}

interface TextEditorCanvasProps {
  fileId: string;
  onEditsChange: (edits: TextEditOp[]) => void;
  onSignatureFlag: (hasSig: boolean) => void;
  onSwitchToOcr: () => void;
}

export const TextEditorCanvas: React.FC<TextEditorCanvasProps> = ({
  fileId,
  onEditsChange,
  onSignatureFlag,
  onSwitchToOcr,
}) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [inspection, setInspection] = useState<PdfTextInspection | null>(null);
  const [loadError, setLoadError] = useState("");
  const [pageNum, setPageNum] = useState(1);
  const [dims, setDims] = useState({ width: 640, height: 840 });
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedBlock, setSelectedBlock] = useState<TextBlock | null>(null);

  const [history, setHistory] = useState<Record<string, TextEditOp>[]>([{}]);
  const [histIdx, setHistIdx] = useState(0);
  const editsMap = history[histIdx] || {};

  const [dragBlockId, setDragBlockId] = useState<string | null>(null);
  const [dragOffset, setDragOffset] = useState<[number, number]>([0, 0]);
  const [customBlocks, setCustomBlocks] = useState<TextBlock[]>([]);

  const addNewTextBlock = () => {
    const id = `custom_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    const blk: TextBlock = {
      id,
      page: pageNum,
      text: "",
      x: 0.1,
      y: 0.12,
      width: 0.4,
      height: 0.03,
      fontname: "NotoSans-Regular",
      size: 12,
      color: "#111827",
      bold: false,
      italic: false,
      editable: true,
      reason: "",
    };
    setCustomBlocks((prev) => [...prev, blk]);
    setSelectedBlock(blk);
    upsertBlockEdit(blk, { new_text: "New text" });
  };

  const deleteCustomBlock = (id: string) => {
    setCustomBlocks((prev) => prev.filter((b) => b.id !== id));
    const next = { ...editsMap };
    delete next[id];
    commitEdits(next);
    if (selectedBlock?.id === id) setSelectedBlock(null);
  };

  const wrapPreviewLines = (text: string, maxWidthPx: number, fontSizePx: number): string[] => {
    const avgCharW = Math.max(4.5, fontSizePx * 0.54);
    const maxChars = Math.max(12, Math.floor(maxWidthPx / avgCharW));
    const out: string[] = [];
    for (const rawLine of text.replace(/\r\n/g, "\n").split("\n")) {
      if (!rawLine) {
        out.push("");
        continue;
      }
      if (rawLine.length <= maxChars) {
        out.push(rawLine);
        continue;
      }
      const words = rawLine.split(" ");
      let cur = "";
      for (const w of words) {
        const cand = cur ? `${cur} ${w}` : w;
        if (cur && cand.length > maxChars) {
          out.push(cur);
          cur = w;
        } else {
          cur = cand;
        }
      }
      if (cur) out.push(cur);
    }
    return out.length ? out : [""];
  };

  useEffect(() => {
    setLoadError("");
    setInspection(null);
    fetchPdfTextBlocks(fileId)
      .then((data) => {
        setInspection(data);
        onSignatureFlag(data.has_signature);
      })
      .catch((err) => {
        setLoadError(err instanceof Error ? err.message : "Could not inspect PDF text.");
      });
  }, [fileId]);

  useEffect(() => {
    let cancelled = false;
    async function render() {
      const doc = await pdfjsLib.getDocument({ url: previewUrl(fileId), withCredentials: true }).promise;
      if (cancelled) return;
      const page = await doc.getPage(Math.min(pageNum, doc.numPages));
      const vp = page.getViewport({ scale: 1.15 });
      const canvas = canvasRef.current;
      if (!canvas) return;
      canvas.width = Math.floor(vp.width);
      canvas.height = Math.floor(vp.height);
      setDims({ width: canvas.width, height: canvas.height });
      const ctx = canvas.getContext("2d");
      if (ctx) await page.render({ canvasContext: ctx, viewport: vp }).promise;
    }
    render().catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [fileId, pageNum]);

  const commitEdits = (nextMap: Record<string, TextEditOp>) => {
    const sliced = history.slice(0, histIdx + 1);
    sliced.push(nextMap);
    setHistory(sliced);
    setHistIdx(sliced.length - 1);
    onEditsChange(Object.values(nextMap));
  };

  const undo = () => {
    if (histIdx > 0) {
      const idx = histIdx - 1;
      setHistIdx(idx);
      onEditsChange(Object.values(history[idx]));
    }
  };

  const redo = () => {
    if (histIdx < history.length - 1) {
      const idx = histIdx + 1;
      setHistIdx(idx);
      onEditsChange(Object.values(history[idx]));
    }
  };

  const pageInfo = inspection?.pages.find((p) => p.page === pageNum);
  const currentEdit = selectedBlock ? editsMap[selectedBlock.id] : undefined;

  const upsertBlockEdit = (block: TextBlock, patch: Partial<TextEditOp>, applyAllPages = false) => {
    const next = { ...editsMap };
    const targets = applyAllPages && inspection
      ? inspection.pages.flatMap((p) => p.blocks).filter((b) => b.editable && b.text === block.text)
      : [block];

    for (const b of targets) {
      const existing = next[b.id] || {
        id: b.id,
        page: b.page,
        old_text: b.text,
        new_text: b.text,
        orig_x: b.x,
        orig_y: b.y,
        orig_width: b.width,
        orig_height: b.height,
        new_x: b.x,
        new_y: b.y,
        size: b.size,
        color: b.color,
        fontname: b.fontname,
        bold: b.bold,
        italic: b.italic,
      };
      next[b.id] = { ...existing, ...patch };
    }
    commitEdits(next);
  };

  if (loadError) return <div className="error-box" role="alert">{loadError}</div>;

  return (
    <div style={{ marginTop: 14 }}>
      {inspection?.has_signature && (
        <div className="warning-box" style={{ marginBottom: 10 }}>
          This PDF contains a digital signature. Editing text will invalidate the signature.
        </div>
      )}
      {inspection?.has_forms && (
        <div className="warning-box" style={{ marginBottom: 10 }}>
          Form fields detected: existing form fields will be preserved, while static page text can be edited below.
        </div>
      )}
      {pageInfo?.is_scanned && (
        <div className="warning-box" style={{ marginBottom: 10, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
          <span>This page appears to be scanned (no selectable text). Scanned text cannot be edited cleanly without OCR first.</span>
          <button type="button" className="btn btn-sm btn-primary" onClick={onSwitchToOcr}>
            Run OCR PDF first
          </button>
        </div>
      )}

      <div className="warning-box" style={{ marginBottom: 10 }}>
        Long edits do not reflow surrounding paragraphs. Font fallback (Noto Sans / Noto Sans Tamil) is used if the original font lacks glyphs.
      </div>

      <div className="editor-toolbar">
        <button type="button" className="btn btn-sm" disabled={pageNum <= 1} onClick={() => setPageNum((p) => p - 1)}>
          Prev page
        </button>
        <span style={{ fontSize: "0.86rem" }}>
          Page {pageNum} / {inspection?.total_pages || 1}
        </span>
        <button
          type="button"
          className="btn btn-sm"
          disabled={!inspection || pageNum >= inspection.total_pages}
          onClick={() => setPageNum((p) => p + 1)}
        >
          Next page
        </button>
        <button type="button" className="btn btn-sm" disabled={histIdx === 0} onClick={undo}>
          <Undo2 size={14} /> Undo
        </button>
        <button type="button" className="btn btn-sm" disabled={histIdx >= history.length - 1} onClick={redo}>
          <Redo2 size={14} /> Redo
        </button>
        <button type="button" className="btn btn-sm btn-primary" onClick={addNewTextBlock}>
          <Plus size={14} /> Add text
        </button>
      </div>

      {selectedBlock && (
        <div className="editor-toolbar" style={{ background: "var(--accent-soft)", borderColor: "var(--gold-line)" }}>
          {!selectedBlock.editable ? (
            <span style={{ color: "var(--danger)", fontSize: "0.86rem" }}>
              Not editable: {selectedBlock.reason}
            </span>
          ) : (
            <>
              <span
                style={{
                  fontSize: "0.78rem",
                  fontWeight: 600,
                  background: "#ffffff",
                  border: "1px solid var(--gold-line)",
                  color: "var(--accent)",
                  padding: "3px 8px",
                  borderRadius: 999,
                }}
                title="Identified font from uploaded PDF"
              >
                Font: {selectedBlock.fontname}
              </span>
              <textarea
                rows={2}
                aria-label="Edit block text"
                placeholder="Type text (press Enter for a new line)"
                value={currentEdit?.new_text ?? selectedBlock.text}
                onChange={(e) => upsertBlockEdit(selectedBlock, { new_text: e.target.value })}
                style={{
                  flex: "1 1 260px",
                  padding: "6px 10px",
                  borderRadius: 6,
                  border: "1px solid var(--border-strong)",
                  fontFamily: "inherit",
                  fontSize: "0.9rem",
                  resize: "vertical",
                }}
              />
              <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: "0.82rem" }}>
                Size
                <input
                  type="number"
                  min={6}
                  max={96}
                  value={currentEdit?.size ?? selectedBlock.size}
                  onChange={(e) => upsertBlockEdit(selectedBlock, { size: Number(e.target.value) })}
                  style={{ width: 64, padding: "5px 6px", borderRadius: 6, border: "1px solid var(--border-strong)" }}
                />
              </label>
              <input
                type="color"
                aria-label="Text color"
                value={currentEdit?.color ?? selectedBlock.color}
                onChange={(e) => upsertBlockEdit(selectedBlock, { color: e.target.value })}
              />
              <button
                type="button"
                className="btn btn-sm"
                onClick={() =>
                  upsertBlockEdit(
                    selectedBlock,
                    {
                      new_text: currentEdit?.new_text ?? selectedBlock.text,
                      size: currentEdit?.size ?? selectedBlock.size,
                      color: currentEdit?.color ?? selectedBlock.color,
                    },
                    true
                  )
                }
              >
                Apply to all pages
              </button>
              <span style={{ fontSize: "0.78rem", color: "var(--muted)", display: "inline-flex", alignItems: "center", gap: 4 }}>
                <Move size={13} /> Drag block to move
              </span>
              {selectedBlock.id.startsWith("custom_") && (
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ color: "var(--danger)", borderColor: "var(--danger)" }}
                  onClick={() => deleteCustomBlock(selectedBlock.id)}
                >
                  <Trash2 size={13} /> Delete
                </button>
              )}
            </>
          )}
        </div>
      )}

      <div className="editor-stage" style={{ width: dims.width, height: dims.height }}>
        <canvas ref={canvasRef} style={{ display: "block" }} />
        <svg
          width={dims.width}
          height={dims.height}
          style={{ position: "absolute", inset: 0 }}
          onPointerMove={(e) => {
            if (!dragBlockId || !inspection) return;
            const rect = e.currentTarget.getBoundingClientRect();
            const nx = Math.max(0, Math.min(0.95, (e.clientX - rect.left) / rect.width - dragOffset[0]));
            const ny = Math.max(0, Math.min(0.95, (e.clientY - rect.top) / rect.height - dragOffset[1]));
            const blk =
              pageInfo?.blocks.find((b) => b.id === dragBlockId) ||
              customBlocks.find((b) => b.id === dragBlockId);
            if (blk) {
              const prev = editsMap[blk.id];
              const next = {
                ...editsMap,
                [blk.id]: {
                  id: blk.id,
                  page: blk.page,
                  old_text: blk.text,
                  new_text: prev?.new_text ?? blk.text,
                  orig_x: blk.x,
                  orig_y: blk.y,
                  orig_width: blk.width,
                  orig_height: blk.height,
                  new_x: nx,
                  new_y: ny,
                  size: prev?.size ?? blk.size,
                  color: prev?.color ?? blk.color,
                  fontname: blk.fontname,
                  bold: prev?.bold ?? blk.bold,
                  italic: prev?.italic ?? blk.italic,
                },
              };
              setHistory((h) => [...h.slice(0, histIdx), next]);
              onEditsChange(Object.values(next));
            }
          }}
          onPointerUp={() => setDragBlockId(null)}
        >
          {[...(pageInfo?.blocks ?? []), ...customBlocks.filter((b) => b.page === pageNum)].map((b) => {
            const ed = editsMap[b.id];
            const bx = (ed?.new_x ?? b.x) * dims.width;
            const by = (ed?.new_y ?? b.y) * dims.height;
            const fontSizePx = Math.max(8, (ed?.size ?? b.size) * 1.15);
            const lineHeightPx = fontSizePx * 1.25;
            const origW = b.width * dims.width;
            const availRightPx = Math.max(60, dims.width - bx - 16);
            const maxWrapW = origW > 0 ? Math.min(availRightPx, Math.max(origW, 220)) : availRightPx;
            const lines = ed ? wrapPreviewLines(ed.new_text, maxWrapW, fontSizePx) : [];
            const bw = ed ? Math.max(origW, Math.min(maxWrapW, Math.max(...lines.map((l) => l.length * fontSizePx * 0.56), 40))) : origW;
            const bh = ed ? Math.max(b.height * dims.height, lines.length * lineHeightPx + 4) : b.height * dims.height;
            const isSel = selectedBlock?.id === b.id;
            const isHov = hoveredId === b.id;

            return (
              <g
                key={b.id}
                style={{ cursor: b.editable ? "pointer" : "not-allowed" }}
                onMouseEnter={() => setHoveredId(b.id)}
                onMouseLeave={() => setHoveredId(null)}
                onPointerDown={(e) => {
                  e.stopPropagation();
                  setSelectedBlock(b);
                  if (b.editable) {
                    const rect = e.currentTarget.ownerSVGElement!.getBoundingClientRect();
                    const px = (e.clientX - rect.left) / rect.width;
                    const py = (e.clientY - rect.top) / rect.height;
                    setDragBlockId(b.id);
                    setDragOffset([px - (ed?.new_x ?? b.x), py - (ed?.new_y ?? b.y)]);
                  }
                }}
              >
                <rect
                  x={bx - 2}
                  y={by - 2}
                  width={bw + 4}
                  height={bh + 4}
                  fill={
                    ed
                      ? "rgba(255, 255, 255, 0.92)"
                      : isHov || isSel
                      ? b.editable
                        ? "rgba(216, 159, 3, 0.14)"
                        : "rgba(220, 38, 38, 0.12)"
                      : "transparent"
                  }
                  stroke={
                    isSel
                      ? "#d89f03"
                      : isHov
                      ? b.editable
                        ? "#f0c95a"
                        : "#dc2626"
                      : ed
                      ? "#d89f03"
                      : "transparent"
                  }
                  strokeWidth={isSel ? 2 : 1.5}
                  strokeDasharray={b.editable ? undefined : "4 3"}
                />
                {ed && (
                  <text
                    x={bx}
                    y={by + fontSizePx * 0.92}
                    fill={ed.color}
                    fontSize={fontSizePx}
                    fontWeight={ed.bold ? "bold" : "normal"}
                    fontStyle={ed.italic ? "italic" : "normal"}
                  >
                    {lines.map((line, idx) => (
                      <tspan key={idx} x={bx} dy={idx === 0 ? 0 : lineHeightPx}>
                        {line || " "}
                      </tspan>
                    ))}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
};
