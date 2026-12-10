import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import {
  Circle,
  Eraser,
  Highlighter,
  Image as ImageIcon,
  MousePointerClick,
  Move,
  Pencil,
  Plus,
  Redo2,
  Replace,
  Square,
  Trash2,
  Undo2,
} from "lucide-react";
import {
  fetchPdfTextBlocks,
  IS_STATIC_MODE,
  previewUrl,
  type PdfTextInspection,
  type TextBlock,
} from "../api/client";
import type { EditItem } from "./PdfEditorCanvas";
import type { TextEditOp } from "./TextEditorCanvas";

type EditorMode = "select_text" | "replace_region" | "erase" | "highlight" | "rect" | "circle" | "draw" | "image";

interface EditorSnapshot {
  edits: Record<string, TextEditOp>;
  items: EditItem[];
}

interface UnifiedPdfEditorProps {
  fileId: string;
  onChange: (payload: { edits: TextEditOp[]; items: EditItem[] }) => void;
  onSignatureFlag: (hasSig: boolean) => void;
  onSwitchToOcr: () => void;
}

export const UnifiedPdfEditor: React.FC<UnifiedPdfEditorProps> = ({
  fileId,
  onChange,
  onSignatureFlag,
  onSwitchToOcr,
}) => {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [inspection, setInspection] = useState<PdfTextInspection | null>(null);
  const [loadError, setLoadError] = useState("");
  const [pageNum, setPageNum] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [dims, setDims] = useState({ width: 640, height: 840 });

  const [mode, setMode] = useState<EditorMode>("select_text");
  const [color, setColor] = useState("#111827");
  const [fontSize, setFontSize] = useState(14);

  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedBlock, setSelectedBlock] = useState<TextBlock | null>(null);
  const [customBlocks, setCustomBlocks] = useState<TextBlock[]>([]);

  const [history, setHistory] = useState<EditorSnapshot[]>([{ edits: {}, items: [] }]);
  const [histIdx, setHistIdx] = useState(0);
  const currentSnap = history[histIdx] || { edits: {}, items: [] };
  const editsMap = currentSnap.edits;
  const items = currentSnap.items;

  const [dragBlockId, setDragBlockId] = useState<string | null>(null);
  const dragStart = useRef<[number, number]>([0, 0]);
  const [dragOffset, setDragOffset] = useState<[number, number]>([0, 0]);
  const [drawingShape, setDrawingShape] = useState<EditItem | null>(null);
  const [replacingRect, setReplacingRect] = useState<{ x: number; y: number; width: number; height: number } | null>(null);
  const [pendingImageData, setPendingImageData] = useState<string>("");

  useEffect(() => {
    setLoadError("");
    setInspection(null);
    if (IS_STATIC_MODE) {
      onSignatureFlag(false);
      return;
    }
    fetchPdfTextBlocks(fileId)
      .then((data) => {
        setInspection(data);
        setTotalPages(data.total_pages);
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
      setTotalPages(doc.numPages);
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

  const commit = (next: EditorSnapshot) => {
    const sliced = history.slice(0, histIdx + 1);
    sliced.push(next);
    setHistory(sliced);
    setHistIdx(sliced.length - 1);
    onChange({ edits: Object.values(next.edits), items: next.items });
  };

  const undo = () => {
    if (histIdx > 0) {
      const idx = histIdx - 1;
      setHistIdx(idx);
      const snap = history[idx];
      onChange({ edits: Object.values(snap.edits), items: snap.items });
    }
  };

  const redo = () => {
    if (histIdx < history.length - 1) {
      const idx = histIdx + 1;
      setHistIdx(idx);
      const snap = history[idx];
      onChange({ edits: Object.values(snap.edits), items: snap.items });
    }
  };

  const upsertBlockEdit = (block: TextBlock, patch: Partial<TextEditOp>, applyAllPages = false) => {
    const nextEdits = { ...editsMap };
    const targets = applyAllPages && inspection && block.text
      ? inspection.pages.flatMap((p) => p.blocks).filter((b) => b.editable && b.text === block.text)
      : [block];

    for (const b of targets) {
      const prev = nextEdits[b.id];
      nextEdits[b.id] = {
        id: b.id,
        page: b.page,
        old_text: b.text,
        new_text: prev?.new_text ?? b.text,
        orig_x: b.x,
        orig_y: b.y,
        orig_width: b.width,
        orig_height: b.height,
        new_x: prev?.new_x ?? b.x,
        new_y: prev?.new_y ?? b.y,
        size: prev?.size ?? b.size,
        color: prev?.color ?? b.color,
        fontname: b.fontname,
        bold: prev?.bold ?? b.bold,
        italic: prev?.italic ?? b.italic,
        ...(b.is_scanned_ocr ? { is_scanned_ocr: true } : {}),
        ...patch,
      };
    }
    commit({ edits: nextEdits, items });
  };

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
      size: fontSize,
      color,
      bold: false,
      italic: false,
      editable: true,
      reason: "",
    };
    setCustomBlocks((prev) => [...prev, blk]);
    setSelectedBlock(blk);
    setMode("select_text");
    upsertBlockEdit(blk, { new_text: "New text" });
  };

  const deleteCustomBlock = (id: string) => {
    setCustomBlocks((prev) => prev.filter((b) => b.id !== id));
    const nextEdits = { ...editsMap };
    delete nextEdits[id];
    commit({ edits: nextEdits, items });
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

  const handleImagePick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    if (!f) return;
    const reader = new FileReader();
    reader.onload = () => {
      setPendingImageData(String(reader.result || ""));
      setMode("image");
    };
    reader.readAsDataURL(f);
  };

  const pageInfo = inspection?.pages.find((p) => p.page === pageNum);
  const currentEdit = selectedBlock ? editsMap[selectedBlock.id] : undefined;
  const pageBlocks = [...(pageInfo?.blocks ?? []), ...customBlocks.filter((b) => b.page === pageNum)];

  return (
    <div style={{ display: "grid", gap: 10 }}>
      {loadError && <div className="alert error">{loadError}</div>}

      {inspection?.has_signature && (
        <div className="alert" style={{ background: "#fef2f2", borderColor: "#fecaca", color: "#991b1b" }}>
          This PDF has a digital signature. Editing it will invalidate the signature.
        </div>
      )}

      {pageInfo?.is_scanned && pageBlocks.length === 0 && (
        <div
          className="alert"
          style={{
            background: "#fffbeb",
            borderColor: "#fde68a",
            color: "#92400e",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 8,
          }}
        >
          <span>
            Scanned page detected{inspection?.ocr_available === false ? " (Tesseract OCR not installed locally)" : ""}. Use{" "}
            <strong>Erase / Patch</strong> to cover any text/stamp and <strong>+ Add text</strong> or <strong>Image</strong> to replace it.
          </span>
          {!IS_STATIC_MODE && (
            <button type="button" className="btn btn-sm" onClick={onSwitchToOcr}>
              Run OCR PDF first
            </button>
          )}
        </div>
      )}

      {pageInfo?.is_scanned && pageBlocks.length > 0 && (
        <div className="alert" style={{ background: "var(--accent-soft)", borderColor: "var(--gold-line)", color: "var(--gold-ink)" }}>
          Scanned page: OCR detected {pageBlocks.length} editable text line(s). Click any line to edit, or use{" "}
          <strong>Erase / Patch</strong> for stamps and marks.
        </div>
      )}

      <div className="editor-toolbar">
        <button type="button" className="btn btn-sm" disabled={pageNum <= 1} onClick={() => setPageNum((p) => p - 1)}>
          Prev
        </button>
        <span style={{ fontSize: "0.84rem" }}>
          Page {pageNum} / {totalPages}
        </span>
        <button
          type="button"
          className="btn btn-sm"
          disabled={pageNum >= totalPages}
          onClick={() => setPageNum((p) => p + 1)}
        >
          Next
        </button>

        <button
          type="button"
          className={`btn btn-sm ${mode === "select_text" ? "btn-primary" : ""}`}
          onClick={() => setMode("select_text")}
        >
          <MousePointerClick size={14} /> Edit Text
        </button>
        <button type="button" className="btn btn-sm btn-primary" onClick={addNewTextBlock}>
          <Plus size={14} /> Add text
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mode === "replace_region" ? "btn-primary" : ""}`}
          onClick={() => setMode("replace_region")}
          title="Drag over any scanned text to clean it and type replacement text in one step"
        >
          <Replace size={14} /> Replace Area
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mode === "erase" ? "btn-primary" : ""}`}
          onClick={() => setMode("erase")}
          title="Cover or erase scanned text, stamps, or marks"
        >
          <Eraser size={14} /> Erase / Patch
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mode === "highlight" ? "btn-primary" : ""}`}
          onClick={() => setMode("highlight")}
        >
          <Highlighter size={14} /> Highlight
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mode === "rect" ? "btn-primary" : ""}`}
          onClick={() => setMode("rect")}
        >
          <Square size={14} /> Rect
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mode === "circle" ? "btn-primary" : ""}`}
          onClick={() => setMode("circle")}
        >
          <Circle size={14} /> Circle
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mode === "draw" ? "btn-primary" : ""}`}
          onClick={() => setMode("draw")}
        >
          <Pencil size={14} /> Draw
        </button>
        <label className="btn btn-sm" style={{ cursor: "pointer" }}>
          <ImageIcon size={14} /> Image
          <input type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={handleImagePick} />
        </label>

        <input type="color" aria-label="Editor color" value={color} onChange={(e) => setColor(e.target.value)} />
        <button type="button" className="btn btn-sm" disabled={histIdx === 0} onClick={undo}>
          <Undo2 size={14} /> Undo
        </button>
        <button type="button" className="btn btn-sm" disabled={histIdx >= history.length - 1} onClick={redo}>
          <Redo2 size={14} /> Redo
        </button>
      </div>

      {selectedBlock && mode === "select_text" && (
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
                  onChange={(e) => {
                    const sz = Number(e.target.value);
                    setFontSize(sz);
                    upsertBlockEdit(selectedBlock, { size: sz });
                  }}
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
                className={`btn btn-sm ${(currentEdit?.bold ?? selectedBlock.bold) ? "btn-primary" : ""}`}
                style={{ fontWeight: 700, minWidth: 28 }}
                title="Bold"
                onClick={() => upsertBlockEdit(selectedBlock, { bold: !(currentEdit?.bold ?? selectedBlock.bold) })}
              >
                B
              </button>
              <button
                type="button"
                className={`btn btn-sm ${(currentEdit?.italic ?? selectedBlock.italic) ? "btn-primary" : ""}`}
                style={{ fontStyle: "italic", minWidth: 28 }}
                title="Italic"
                onClick={() => upsertBlockEdit(selectedBlock, { italic: !(currentEdit?.italic ?? selectedBlock.italic) })}
              >
                I
              </button>
              {!selectedBlock.id.startsWith("custom_") && (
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
              )}
              <span style={{ fontSize: "0.78rem", color: "var(--muted)", display: "inline-flex", alignItems: "center", gap: 4 }}>
                <Move size={13} /> Drag block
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
          style={{ position: "absolute", inset: 0, cursor: mode === "select_text" ? "default" : "crosshair" }}
          onPointerDown={(e) => {
            if (mode === "select_text") return;
            const rect = e.currentTarget.getBoundingClientRect();
            const px = (e.clientX - rect.left) / rect.width;
            const py = (e.clientY - rect.top) / rect.height;
            dragStart.current = [px, py];
            if (mode === "image") {
              if (!pendingImageData) return;
              commit({
                edits: editsMap,
                items: [...items, { page: pageNum, type: "image", x: px, y: py, width: 0.22, height: 0.16, dataUrl: pendingImageData }],
              });
              setMode("select_text");
              return;
            }
            if (mode === "draw") {
              setDrawingShape({ page: pageNum, type: "draw", points: [[px, py]], color });
              return;
            }
            if (mode === "replace_region") {
              setReplacingRect({ x: px, y: py, width: 0, height: 0 });
              return;
            }
            if (mode === "erase" || mode === "rect" || mode === "circle" || mode === "highlight") {
              setDrawingShape({
                page: pageNum,
                type: mode,
                x: px,
                y: py,
                width: 0,
                height: 0,
                color: mode === "erase" ? "auto" : color,
              });
            }
          }}
          onPointerMove={(e) => {
            const rect = e.currentTarget.getBoundingClientRect();
            const px = (e.clientX - rect.left) / rect.width;
            const py = (e.clientY - rect.top) / rect.height;

            if (dragBlockId && mode === "select_text") {
              const nx = Math.max(0, Math.min(0.95, px - dragOffset[0]));
              const ny = Math.max(0, Math.min(0.95, py - dragOffset[1]));
              const blk = pageBlocks.find((b) => b.id === dragBlockId);
              if (blk) {
                const prev = editsMap[blk.id];
                const nextEdits = {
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
                    ...(blk.is_scanned_ocr ? { is_scanned_ocr: true } : {}),
                  },
                };
                setHistory((h) => [...h.slice(0, histIdx), { edits: nextEdits, items }]);
                onChange({ edits: Object.values(nextEdits), items });
              }
              return;
            }

            if (replacingRect) {
              const [sx, sy] = dragStart.current;
              setReplacingRect({
                x: Math.min(sx, px),
                y: Math.min(sy, py),
                width: Math.abs(px - sx),
                height: Math.abs(py - sy),
              });
              return;
            }
            if (!drawingShape) return;
            if (drawingShape.type === "draw") {
              setDrawingShape({ ...drawingShape, points: [...(drawingShape.points || []), [px, py]] });
            } else {
              const [sx, sy] = dragStart.current;
              setDrawingShape({ ...drawingShape, width: Math.abs(px - sx), height: Math.abs(py - sy), x: Math.min(sx, px), y: Math.min(sy, py) });
            }
          }}
          onPointerUp={() => {
            setDragBlockId(null);
            if (replacingRect) {
              const rBox = replacingRect;
              setReplacingRect(null);
              if (rBox.width > 0.01 && rBox.height > 0.008) {
                const estPt = Math.max(8, Math.min(36, Math.round((rBox.height * dims.height) / 1.15 * 0.78)));
                const id = `custom_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
                const blk: TextBlock = {
                  id,
                  page: pageNum,
                  text: "",
                  x: rBox.x,
                  y: rBox.y,
                  width: rBox.width,
                  height: rBox.height,
                  fontname: "NotoSans-Regular",
                  size: estPt,
                  color,
                  bold: false,
                  italic: false,
                  editable: true,
                  reason: "",
                };
                const patchItem: EditItem = {
                  page: pageNum,
                  type: "erase",
                  x: rBox.x,
                  y: rBox.y,
                  width: rBox.width,
                  height: rBox.height,
                  color: "auto",
                };
                const nextEdits = {
                  ...editsMap,
                  [blk.id]: {
                    id: blk.id,
                    page: pageNum,
                    old_text: "",
                    new_text: "Replaced text",
                    orig_x: rBox.x,
                    orig_y: rBox.y,
                    orig_width: rBox.width,
                    orig_height: rBox.height,
                    new_x: rBox.x,
                    new_y: rBox.y,
                    size: estPt,
                    color,
                    fontname: blk.fontname,
                    bold: false,
                    italic: false,
                  },
                };
                setCustomBlocks((prev) => [...prev, blk]);
                setSelectedBlock(blk);
                setMode("select_text");
                commit({ edits: nextEdits, items: [...items, patchItem] });
              }
              return;
            }
            if (!drawingShape) return;
            if (drawingShape.type === "draw" || ((drawingShape.width ?? 0) > 0.008 && (drawingShape.height ?? 0) > 0.008)) {
              commit({ edits: editsMap, items: [...items, drawingShape] });
            }
            setDrawingShape(null);
          }}
        >
          {/* 1. Annotations & Erase Patches */}
          {[
            ...items.filter((it) => it.page === pageNum),
            ...(drawingShape ? [drawingShape] : []),
            ...(replacingRect ? [{ page: pageNum, type: "erase" as const, ...replacingRect, color: "#ffffff" }] : []),
          ].map((it, idx) => {
            if (it.type === "erase") {
              return (
                <rect
                  key={`ann_${idx}`}
                  x={(it.x ?? 0) * dims.width}
                  y={(it.y ?? 0) * dims.height}
                  width={(it.width ?? 0) * dims.width}
                  height={(it.height ?? 0) * dims.height}
                  fill={!it.color || it.color === "auto" ? "#ffffff" : it.color}
                  stroke="#94a3b8"
                  strokeDasharray="3 2"
                />
              );
            }
            if (it.type === "rect" || it.type === "highlight") {
              return (
                <rect
                  key={`ann_${idx}`}
                  x={(it.x ?? 0) * dims.width}
                  y={(it.y ?? 0) * dims.height}
                  width={(it.width ?? 0) * dims.width}
                  height={(it.height ?? 0) * dims.height}
                  fill={it.type === "highlight" ? it.color || "#fde047" : "none"}
                  fillOpacity={it.type === "highlight" ? 0.35 : 0}
                  stroke={it.type === "rect" ? it.color || "#2563eb" : "none"}
                  strokeWidth={2}
                />
              );
            }
            if (it.type === "circle") {
              const rx = ((it.width ?? 0) * dims.width) / 2;
              const ry = ((it.height ?? 0) * dims.height) / 2;
              return (
                <ellipse
                  key={`ann_${idx}`}
                  cx={(it.x ?? 0) * dims.width + rx}
                  cy={(it.y ?? 0) * dims.height + ry}
                  rx={rx}
                  ry={ry}
                  fill="none"
                  stroke={it.color || "#2563eb"}
                  strokeWidth={2}
                />
              );
            }
            if (it.type === "draw" && it.points?.length) {
              const d = it.points.map(([px, py], i) => `${i === 0 ? "M" : "L"} ${px * dims.width} ${py * dims.height}`).join(" ");
              return <path key={`ann_${idx}`} d={d} fill="none" stroke={it.color || "#2563eb"} strokeWidth={2.5} strokeLinecap="round" />;
            }
            if (it.type === "image" && it.dataUrl) {
              return (
                <image
                  key={`ann_${idx}`}
                  href={it.dataUrl}
                  x={(it.x ?? 0) * dims.width}
                  y={(it.y ?? 0) * dims.height}
                  width={(it.width ?? 0.2) * dims.width}
                  height={(it.height ?? 0.15) * dims.height}
                />
              );
            }
            return null;
          })}

          {/* 2. Editable Text Blocks (Native + OCR + Custom Added) */}
          {pageBlocks.map((b) => {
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
                style={{ cursor: mode === "select_text" ? (b.editable ? "pointer" : "not-allowed") : "crosshair", pointerEvents: mode === "select_text" ? "auto" : "none" }}
                onMouseEnter={() => setHoveredId(b.id)}
                onMouseLeave={() => setHoveredId(null)}
                onPointerDown={(e) => {
                  if (mode !== "select_text") return;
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
                      ? "rgba(255, 255, 255, 0.94)"
                      : isHov || isSel
                      ? b.editable
                        ? "rgba(216, 159, 3, 0.14)"
                        : "rgba(220, 38, 38, 0.12)"
                      : "transparent"
                  }
                  stroke={isSel ? "#d89f03" : isHov ? (b.editable ? "#f0c95a" : "#dc2626") : ed ? "#d89f03" : "transparent"}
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
