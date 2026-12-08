import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { Redo2, Undo2 } from "lucide-react";
import { previewUrl } from "../api/client";

export interface EditItem {
  type: "text" | "rect" | "circle" | "highlight" | "draw" | "image";
  page: number;
  x?: number;
  y?: number;
  width?: number;
  height?: number;
  text?: string;
  fontSize?: number;
  color?: string;
  lineWidth?: number;
  points?: [number, number][];
  dataUrl?: string;
}

export interface RedactBox {
  page: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

interface PdfEditorCanvasProps {
  fileId: string;
  mode: "edit" | "redact" | "crop";
  onEditItemsChange?: (items: EditItem[]) => void;
  onRedactBoxesChange?: (boxes: RedactBox[]) => void;
  onCropBoxChange?: (box: { x: number; y: number; width: number; height: number }, page: number) => void;
}

export const PdfEditorCanvas: React.FC<PdfEditorCanvasProps> = ({
  fileId,
  mode,
  onEditItemsChange,
  onRedactBoxesChange,
  onCropBoxChange,
}) => {
  const bgCanvasRef = useRef<HTMLCanvasElement>(null);
  const [pageNum, setPageNum] = useState(1);
  const [numPages, setNumPages] = useState(1);
  const [dims, setDims] = useState({ width: 600, height: 800 });

  // Edit state with undo/redo
  const [activeTool, setActiveTool] = useState<"text" | "rect" | "circle" | "highlight" | "draw" | "image">("text");
  const [color, setColor] = useState("#dc2626");
  const [textInput, setTextInput] = useState("Approved");
  const [history, setHistory] = useState<EditItem[][]>([[]]);
  const [histIdx, setHistIdx] = useState(0);
  const items = history[histIdx] || [];

  // Redact & Crop state
  const [redactBoxes, setRedactBoxes] = useState<RedactBox[]>([]);
  const [cropBox, setCropBox] = useState({ x: 0.05, y: 0.05, width: 0.9, height: 0.9 });

  // Dragging state
  const [dragStart, setDragStart] = useState<[number, number] | null>(null);
  const [dragCurrent, setDragCurrent] = useState<[number, number] | null>(null);
  const [drawPoints, setDrawPoints] = useState<[number, number][]>([]);

  useEffect(() => {
    let cancelled = false;
    async function renderPage() {
      const doc = await pdfjsLib.getDocument({ url: previewUrl(fileId), withCredentials: true }).promise;
      if (cancelled) return;
      setNumPages(doc.numPages);
      const page = await doc.getPage(Math.min(pageNum, doc.numPages));
      const viewport = page.getViewport({ scale: 1.15 });
      const canvas = bgCanvasRef.current;
      if (!canvas) return;
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      setDims({ width: canvas.width, height: canvas.height });
      const ctx = canvas.getContext("2d");
      if (ctx) {
        await page.render({ canvasContext: ctx, viewport }).promise;
      }
    }
    renderPage().catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [fileId, pageNum]);

  const pushEditItems = (next: EditItem[]) => {
    const sliced = history.slice(0, histIdx + 1);
    sliced.push(next);
    setHistory(sliced);
    setHistIdx(sliced.length - 1);
    onEditItemsChange?.(next);
  };

  const undo = () => {
    if (histIdx > 0) {
      const nextIdx = histIdx - 1;
      setHistIdx(nextIdx);
      onEditItemsChange?.(history[nextIdx]);
    }
  };

  const redo = () => {
    if (histIdx < history.length - 1) {
      const nextIdx = histIdx + 1;
      setHistIdx(nextIdx);
      onEditItemsChange?.(history[nextIdx]);
    }
  };

  const getNormCoords = (e: React.PointerEvent<SVGSVGElement>): [number, number] => {
    const rect = e.currentTarget.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const y = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    return [x, y];
  };

  const handlePointerDown = (e: React.PointerEvent<SVGSVGElement>) => {
    const pt = getNormCoords(e);
    if (mode === "edit" && activeTool === "text") {
      pushEditItems([
        ...items,
        { type: "text", page: pageNum, x: pt[0], y: pt[1], text: textInput || "Text", fontSize: 16, color },
      ]);
      return;
    }
    if (mode === "edit" && activeTool === "draw") {
      setDrawPoints([pt]);
      return;
    }
    setDragStart(pt);
    setDragCurrent(pt);
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const pt = getNormCoords(e);
    if (mode === "edit" && activeTool === "draw" && drawPoints.length > 0) {
      setDrawPoints((prev) => [...prev, pt]);
      return;
    }
    if (dragStart) {
      setDragCurrent(pt);
    }
  };

  const handlePointerUp = () => {
    if (mode === "edit" && activeTool === "draw" && drawPoints.length >= 2) {
      pushEditItems([...items, { type: "draw", page: pageNum, points: drawPoints, color, lineWidth: 2.5 }]);
      setDrawPoints([]);
      return;
    }
    if (!dragStart || !dragCurrent) return;
    const x = Math.min(dragStart[0], dragCurrent[0]);
    const y = Math.min(dragStart[1], dragCurrent[1]);
    const width = Math.abs(dragCurrent[0] - dragStart[0]);
    const height = Math.abs(dragCurrent[1] - dragStart[1]);
    setDragStart(null);
    setDragCurrent(null);

    if (width < 0.01 || height < 0.01) return;

    if (mode === "redact") {
      const next = [...redactBoxes, { page: pageNum, x, y, width, height }];
      setRedactBoxes(next);
      onRedactBoxesChange?.(next);
    } else if (mode === "crop") {
      const box = { x, y, width, height };
      setCropBox(box);
      onCropBoxChange?.(box, pageNum);
    } else if (mode === "edit") {
      pushEditItems([...items, { type: activeTool, page: pageNum, x, y, width, height, color }]);
    }
  };

  const handleImageAdd = (file: File) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        pushEditItems([
          ...items,
          { type: "image", page: pageNum, x: 0.15, y: 0.15, width: 0.25, height: 0.2, dataUrl: reader.result },
        ]);
      }
    };
    reader.readAsDataURL(file);
  };

  return (
    <div style={{ marginTop: 14 }}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", marginBottom: 10 }}>
        <button type="button" className="btn btn-sm" disabled={pageNum <= 1} onClick={() => setPageNum((p) => p - 1)}>
          Prev page
        </button>
        <span style={{ fontSize: "0.88rem" }}>
          Page {pageNum} / {numPages}
        </span>
        <button
          type="button"
          className="btn btn-sm"
          disabled={pageNum >= numPages}
          onClick={() => setPageNum((p) => p + 1)}
        >
          Next page
        </button>

        {mode === "edit" && (
          <>
            {(["text", "rect", "circle", "highlight", "draw"] as const).map((t) => (
              <button
                key={t}
                type="button"
                className={`btn btn-sm ${activeTool === t ? "btn-primary" : ""}`}
                onClick={() => setActiveTool(t)}
              >
                {t}
              </button>
            ))}
            <input type="color" aria-label="Annotation color" value={color} onChange={(e) => setColor(e.target.value)} />
            {activeTool === "text" && (
              <input
                type="text"
                aria-label="Text to add"
                value={textInput}
                onChange={(e) => setTextInput(e.target.value)}
                placeholder="Text to stamp"
                style={{ padding: "4px 8px", border: "1px solid var(--border)", borderRadius: 6 }}
              />
            )}
            <label className="btn btn-sm" style={{ cursor: "pointer" }}>
              Add image
              <input
                type="file"
                accept="image/png,image/jpeg"
                style={{ display: "none" }}
                onChange={(e) => {
                  if (e.target.files?.[0]) handleImageAdd(e.target.files[0]);
                }}
              />
            </label>
            <button type="button" className="btn btn-sm" disabled={histIdx === 0} onClick={undo} aria-label="Undo">
              <Undo2 size={14} /> Undo
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={histIdx >= history.length - 1}
              onClick={redo}
              aria-label="Redo"
            >
              <Redo2 size={14} /> Redo
            </button>
          </>
        )}

        {mode === "redact" && (
          <button
            type="button"
            className="btn btn-sm btn-danger"
            onClick={() => {
              const next = redactBoxes.slice(0, -1);
              setRedactBoxes(next);
              onRedactBoxesChange?.(next);
            }}
            disabled={redactBoxes.length === 0}
          >
            Undo box ({redactBoxes.length})
          </button>
        )}
      </div>

      <div className="editor-stage" style={{ width: dims.width, height: dims.height }}>
        <canvas ref={bgCanvasRef} style={{ display: "block" }} />
        <svg
          width={dims.width}
          height={dims.height}
          style={{ position: "absolute", inset: 0, cursor: "crosshair", touchAction: "none" }}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
        >
          {mode === "edit" &&
            items
              .filter((it) => it.page === pageNum)
              .map((it, i) => {
                if (it.type === "text") {
                  return (
                    <text
                      key={i}
                      x={(it.x || 0) * dims.width}
                      y={(it.y || 0) * dims.height}
                      fill={it.color || "#000"}
                      fontSize={it.fontSize || 16}
                    >
                      {it.text}
                    </text>
                  );
                }
                if (it.type === "rect" || it.type === "highlight") {
                  return (
                    <rect
                      key={i}
                      x={(it.x || 0) * dims.width}
                      y={(it.y || 0) * dims.height}
                      width={(it.width || 0) * dims.width}
                      height={(it.height || 0) * dims.height}
                      fill={it.type === "highlight" ? it.color || "#facc15" : "none"}
                      fillOpacity={it.type === "highlight" ? 0.35 : 0}
                      stroke={it.type === "rect" ? it.color || "#000" : "none"}
                      strokeWidth={2}
                    />
                  );
                }
                if (it.type === "circle") {
                  const rx = ((it.width || 0) * dims.width) / 2;
                  const ry = ((it.height || 0) * dims.height) / 2;
                  return (
                    <ellipse
                      key={i}
                      cx={(it.x || 0) * dims.width + rx}
                      cy={(it.y || 0) * dims.height + ry}
                      rx={rx}
                      ry={ry}
                      fill="none"
                      stroke={it.color || "#000"}
                      strokeWidth={2}
                    />
                  );
                }
                if (it.type === "draw" && it.points) {
                  const d = it.points
                    .map((p, idx) => `${idx === 0 ? "M" : "L"}${p[0] * dims.width},${p[1] * dims.height}`)
                    .join(" ");
                  return <path key={i} d={d} fill="none" stroke={it.color || "#000"} strokeWidth={2.5} />;
                }
                if (it.type === "image" && it.dataUrl) {
                  return (
                    <image
                      key={i}
                      href={it.dataUrl}
                      x={(it.x || 0) * dims.width}
                      y={(it.y || 0) * dims.height}
                      width={(it.width || 0.2) * dims.width}
                      height={(it.height || 0.2) * dims.height}
                    />
                  );
                }
                return null;
              })}

          {mode === "redact" &&
            redactBoxes
              .filter((b) => b.page === pageNum)
              .map((b, i) => (
                <rect
                  key={i}
                  x={b.x * dims.width}
                  y={b.y * dims.height}
                  width={b.width * dims.width}
                  height={b.height * dims.height}
                  fill="#000000"
                />
              ))}

          {mode === "crop" && (
            <rect
              x={cropBox.x * dims.width}
              y={cropBox.y * dims.height}
              width={cropBox.width * dims.width}
              height={cropBox.height * dims.height}
              fill="rgba(37, 99, 235, 0.1)"
              stroke="#2563eb"
              strokeWidth={2}
              strokeDasharray="6 4"
            />
          )}

          {dragStart && dragCurrent && (
            <rect
              x={Math.min(dragStart[0], dragCurrent[0]) * dims.width}
              y={Math.min(dragStart[1], dragCurrent[1]) * dims.height}
              width={Math.abs(dragCurrent[0] - dragStart[0]) * dims.width}
              height={Math.abs(dragCurrent[1] - dragStart[1]) * dims.height}
              fill={mode === "redact" ? "rgba(0,0,0,0.75)" : "rgba(37,99,235,0.2)"}
              stroke="#2563eb"
              strokeWidth={1.5}
            />
          )}
        </svg>
      </div>
    </div>
  );
};
