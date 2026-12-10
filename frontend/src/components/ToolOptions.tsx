import React from "react";
import { IS_STATIC_MODE, type UploadedFile } from "../api/client";
import { PdfPreview } from "./PdfPreview";
import { PdfEditorCanvas, type EditItem, type RedactBox } from "./PdfEditorCanvas";
import { UnifiedPdfEditor } from "./UnifiedPdfEditor";
import { type TextEditOp } from "./TextEditorCanvas";

interface ToolOptionsProps {
  toolId: string;
  files: UploadedFile[];
  options: Record<string, unknown>;
  setOptions: React.Dispatch<React.SetStateAction<Record<string, unknown>>>;
  onSwitchTool?: (toolId: string) => void;
}

export const ToolOptionsFields: React.FC<ToolOptionsProps> = ({ toolId, files, options, setOptions }) => {
  const update = (patch: Record<string, unknown>) =>
    setOptions((prev) => ({ ...prev, ...patch }));

  const selectedPages = (options.pages as number[] | undefined) || [];

  return (
    <div className="options-stack">
      {toolId === "merge" && (
        <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-secondary)" }}>
          Drag or use the arrow buttons on each file card to set the merge order.
        </p>
      )}

      {toolId === "split" && (
        <>
          <label className="field">
            Split mode
            <select
              value={String(options.mode || "each")}
              onChange={(e) => update({ mode: e.target.value })}
            >
              <option value="each">Each page</option>
              <option value="every_n">Every N pages</option>
              <option value="range">Custom ranges</option>
            </select>
          </label>
          {options.mode === "every_n" && (
            <label className="field">
              Pages per split
              <input
                type="number"
                min={1}
                value={Number(options.every_n || 2)}
                onChange={(e) => update({ every_n: Number(e.target.value) })}
              />
            </label>
          )}
          {options.mode === "range" && (
            <label className="field">
              Page ranges (e.g. 1-3, 5)
              <input
                type="text"
                value={String(options.ranges || "")}
                onChange={(e) => update({ ranges: e.target.value })}
                placeholder="1-2, 3"
              />
            </label>
          )}
        </>
      )}

      {(toolId === "remove_pages" || toolId === "extract_pages") && (
        <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-secondary)" }}>
          {selectedPages.length > 0
            ? `Selected pages: ${selectedPages.join(", ")}`
            : "Click page thumbnails below to select pages."}
        </p>
      )}

      {toolId === "rotate" && (
        <>
          <label className="field">
            Rotation angle
            <select
              value={Number(options.angle || 90)}
              onChange={(e) => update({ angle: Number(e.target.value) })}
            >
              <option value={90}>90° clockwise</option>
              <option value={180}>180°</option>
              <option value={270}>270° (90° counter-clockwise)</option>
            </select>
          </label>
          <span style={{ fontSize: "0.84rem", color: "var(--muted)" }}>
            {selectedPages.length > 0
              ? `Rotating ${selectedPages.length} selected page(s)`
              : "Leave unselected to rotate all pages."}
          </span>
        </>
      )}

      {toolId === "compress" && (() => {
        const inputBytes = files[0]?.size_bytes || 0;
        const inputKb = inputBytes > 0 ? Math.max(10, Math.round(inputBytes / 1024)) : 2000;
        const unit = String(options.size_unit || (inputKb >= 1024 ? "MB" : "KB"));
        const level = String(options.level || "medium");
        const defaultTargetKb =
          level === "low"
            ? Math.max(10, Math.round(inputKb * 0.75))
            : level === "high"
            ? Math.max(10, Math.round(inputKb * 0.25))
            : Math.max(10, Math.round(inputKb * 0.5));
        const targetKb = Math.max(10, Math.min(inputKb, Number(options.target_kb ?? defaultTargetKb)));
        const displayVal = unit === "MB" ? Number((targetKb / 1024).toFixed(2)) : targetKb;
        const minDisplay = unit === "MB" ? 0.05 : 10;
        const maxDisplay = unit === "MB" ? Math.max(0.1, Number((inputKb / 1024).toFixed(2))) : inputKb;
        const stepDisplay = unit === "MB" ? 0.05 : 5;
        const origLabel = inputBytes > 0 ? (inputKb >= 1024 ? `${(inputKb / 1024).toFixed(2)} MB` : `${inputKb} KB`) : "—";

        return (
          <>
            <label className="field">
              Compression level
              <select
                value={level}
                onChange={(e) => {
                  const lvl = e.target.value;
                  const nextKb =
                    lvl === "low"
                      ? Math.max(10, Math.round(inputKb * 0.75))
                      : lvl === "high"
                      ? Math.max(10, Math.round(inputKb * 0.25))
                      : lvl === "medium"
                      ? Math.max(10, Math.round(inputKb * 0.5))
                      : targetKb;
                  update({ level: lvl, target_kb: lvl === "target" ? nextKb : undefined });
                }}
              >
                <option value="low">Low (highest quality)</option>
                <option value="medium">Medium (recommended)</option>
                <option value="high">High (smallest size)</option>
                <option value="target">Target size (KB / MB)</option>
              </select>
            </label>
            <label className="field">
              Target file size ({unit})
              <input
                type="range"
                min={minDisplay}
                max={maxDisplay}
                step={stepDisplay}
                value={displayVal}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  const kb = unit === "MB" ? Math.max(10, Math.round(v * 1024)) : Math.max(10, Math.round(v));
                  update({ level: "target", target_kb: kb });
                }}
                style={{ width: "100%" }}
              />
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <input
                  type="number"
                  min={minDisplay}
                  max={maxDisplay}
                  step={stepDisplay}
                  aria-label="Target file size"
                  value={displayVal}
                  onChange={(e) => {
                    const v = Number(e.target.value) || minDisplay;
                    const kb = unit === "MB" ? Math.max(10, Math.round(v * 1024)) : Math.max(10, Math.round(v));
                    update({ level: "target", target_kb: Math.max(10, Math.min(inputKb, kb)) });
                  }}
                  style={{ flex: 1, minWidth: 0 }}
                />
                <select
                  aria-label="Size unit"
                  value={unit}
                  onChange={(e) => update({ size_unit: e.target.value })}
                  style={{ width: 76 }}
                >
                  <option value="KB">KB</option>
                  <option value="MB">MB</option>
                </select>
              </div>
              <span style={{ fontSize: "0.78rem", color: "var(--muted)" }}>
                Target: ≤ {targetKb >= 1024 ? `${(targetKb / 1024).toFixed(2)} MB` : `${targetKb} KB`} · Original: {origLabel}
              </span>
            </label>
          </>
        );
      })()}

      {toolId === "excel_to_pdf" && (
        <>
          <label className="field">
            Orientation
            <select
              value={String(options.orientation || "portrait")}
              onChange={(e) => update({ orientation: e.target.value })}
            >
              <option value="portrait">Portrait</option>
              <option value="landscape">Landscape</option>
            </select>
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: "0.88rem" }}>
            <input
              type="checkbox"
              checked={options.fit_to_width !== false}
              onChange={(e) => update({ fit_to_width: e.target.checked })}
            />
            Fit all columns to page width
          </label>
        </>
      )}

      {toolId === "jpg_to_pdf" && (
        <>
          <label className="field">
            Orientation
            <select
              value={String(options.orientation || "portrait")}
              onChange={(e) => update({ orientation: e.target.value })}
            >
              <option value="portrait">Portrait</option>
              <option value="landscape">Landscape</option>
            </select>
          </label>
          <label className="field">
            Margin (pt)
            <input
              type="number"
              min={0}
              max={100}
              value={Number(options.margin_pt ?? 24)}
              onChange={(e) => update({ margin_pt: Number(e.target.value) })}
            />
          </label>
        </>
      )}

      {toolId === "pdf_to_jpg" && (
        <label className="field">
          JPG Quality (20–95)
          <input
            type="number"
            min={20}
            max={95}
            value={Number(options.quality || 85)}
            onChange={(e) => update({ quality: Number(e.target.value) })}
          />
        </label>
      )}

      {toolId === "protect" && (
        <>
          <label className="field">
            Password (AES-256)
            <input
              type="password"
              value={String(options.password || "")}
              onChange={(e) => update({ password: e.target.value })}
              placeholder="Enter password"
            />
          </label>
          <span style={{ fontSize: "0.82rem", color: "var(--muted)" }}>
            Passwords are encrypted in transit and never stored or logged.
          </span>
        </>
      )}

      {toolId === "page_numbers" && (
        <>
          <label className="field">
            Position
            <select
              value={String(options.position || "bottom-center")}
              onChange={(e) => update({ position: e.target.value })}
            >
              <option value="bottom-center">Bottom center</option>
              <option value="bottom-right">Bottom right</option>
              <option value="bottom-left">Bottom left</option>
              <option value="top-center">Top center</option>
              <option value="top-right">Top right</option>
              <option value="top-left">Top left</option>
            </select>
          </label>
          <label className="field">
            Format
            <select
              value={String(options.format || "1")}
              onChange={(e) => update({ format: e.target.value })}
            >
              <option value="1">1, 2, 3...</option>
              <option value="page_n">Page 1, Page 2...</option>
              <option value="n_of_total">1 / N</option>
              <option value="page_n_of_total">Page 1 of N</option>
            </select>
          </label>
          <label className="field">
            Start number
            <input
              type="number"
              min={1}
              value={Number(options.start_number || 1)}
              onChange={(e) => update({ start_number: Number(e.target.value) })}
            />
          </label>
        </>
      )}

      {toolId === "watermark" && (
        <>
          <label className="field">
            Watermark text (or upload image as 2nd file)
            <input
              type="text"
              value={String(options.text ?? "CONFIDENTIAL")}
              onChange={(e) => update({ text: e.target.value })}
            />
          </label>
          <label className="field">
            Opacity (0.05–1)
            <input
              type="number"
              step="0.05"
              min={0.05}
              max={1}
              value={Number(options.opacity ?? 0.25)}
              onChange={(e) => update({ opacity: Number(e.target.value) })}
            />
          </label>
          <label className="field">
            Angle
            <input
              type="number"
              min={-180}
              max={180}
              value={Number(options.angle ?? 45)}
              onChange={(e) => update({ angle: Number(e.target.value) })}
            />
          </label>
          <label className="field">
            Position
            <select
              value={String(options.position || "center")}
              onChange={(e) => update({ position: e.target.value })}
            >
              <option value="center">Center</option>
              <option value="top-left">Top left</option>
              <option value="top-right">Top right</option>
              <option value="bottom-left">Bottom left</option>
              <option value="bottom-right">Bottom right</option>
            </select>
          </label>
        </>
      )}

      {toolId === "ocr" && (
        <label className="field">
          OCR Language
          <select
            value={String(options.language || "eng+tam")}
            onChange={(e) => update({ language: e.target.value })}
          >
            <option value="eng+tam">English + Tamil</option>
            <option value="eng">English only</option>
            <option value="tam">Tamil only</option>
          </select>
        </label>
      )}

      {toolId === "audio_to_text" && (
        <label className="field">
          Spoken language
          <select
            value={String(options.language || "auto")}
            onChange={(e) => update({ language: e.target.value })}
          >
            <option value="auto">Detect automatically</option>
            <option value="en">English</option>
            <option value="ta">Tamil</option>
          </select>
        </label>
      )}

      {(toolId === "pdf_to_word" || toolId === "pdf_to_excel") && (
        <div className="warning-box" style={{ marginTop: 0 }}>
          {toolId === "pdf_to_word"
            ? "Complex multi-column layouts or vector graphics may shift during conversion."
            : "Scanned PDFs will use OCR table extraction and results should be checked."}
        </div>
      )}

      {toolId === "organize" && (
        <label className="field">
          Page order JSON
          <input
            type="text"
            value={String(options.page_order_text || "")}
            onChange={(e) => {
              const text = e.target.value;
              try {
                const parsed = JSON.parse(text);
                update({ page_order_text: text, page_order: parsed });
              } catch {
                update({ page_order_text: text });
              }
            }}
            placeholder='[{"file_index":0,"page":1}]'
          />
        </label>
      )}

      {toolId === "crop" && (
        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: "0.88rem" }}>
          <input
            type="checkbox"
            checked={options.crop_all !== false}
            onChange={(e) => update({ crop_all: e.target.checked })}
          />
          Apply crop box to all pages
        </label>
      )}

      {(toolId === "word_to_pdf" || toolId === "ppt_to_pdf") && (
        <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-secondary)" }}>
          Ready to convert with macros and external links disabled.
        </p>
      )}

      {toolId === "edit" && (
        <>
          <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-secondary)" }}>
            Edit existing text, patch scanned pages, or add new text, images, shapes, highlights, and drawings.
          </p>
          {Boolean(options.has_signature) && (
            <label style={{ display: "flex", alignItems: "flex-start", gap: 8, fontSize: "0.85rem", color: "var(--danger)" }}>
              <input
                type="checkbox"
                checked={Boolean(options.confirm_break_signature)}
                onChange={(e) => update({ confirm_break_signature: e.target.checked })}
              />
              I understand editing will invalidate the digital signature.
            </label>
          )}
        </>
      )}

      {toolId === "resize_image" && (
        <>
          <label className="field">
            Width (px)
            <input
              type="number"
              min={1}
              max={12000}
              value={Number(options.width || 1024)}
              onChange={(e) => update({ width: Number(e.target.value) })}
            />
          </label>
          <label className="field">
            Height (px)
            <input
              type="number"
              min={1}
              max={12000}
              value={Number(options.height || 1024)}
              onChange={(e) => update({ height: Number(e.target.value) })}
            />
          </label>
        </>
      )}

      {toolId === "upscale" && (
        <>
          <label className="field">
            Mode
            <select
              value={IS_STATIC_MODE ? "standard" : String(options.mode || "ai")}
              onChange={(e) => update({ mode: e.target.value })}
              disabled={IS_STATIC_MODE}
            >
              {!IS_STATIC_MODE && <option value="ai">AI (Real-ESRGAN)</option>}
              <option value="standard">Standard (Browser Canvas / Lanczos)</option>
            </select>
          </label>
          <div className="field">
            <label htmlFor="upscale-scale-input">Scale (1.1x – 8x)</label>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <input
                id="upscale-scale-input"
                type="number"
                step="0.1"
                min={1.1}
                max={8}
                value={Number(options.scale ?? 2)}
                onChange={(e) => update({ scale: Number(e.target.value) })}
                style={{ flex: 1, minWidth: 0 }}
              />
              <button
                type="button"
                className={`btn btn-sm ${Number(options.scale ?? 2) === 2 ? "btn-primary" : ""}`}
                onClick={() => update({ scale: 2 })}
              >
                2x
              </button>
              <button
                type="button"
                className={`btn btn-sm ${Number(options.scale ?? 2) === 4 ? "btn-primary" : ""}`}
                onClick={() => update({ scale: 4 })}
              >
                4x
              </button>
            </div>
          </div>
          <label className="field">
            Output format
            <select
              value={String(options.output_format || "same")}
              onChange={(e) => update({ output_format: e.target.value })}
            >
              <option value="same">Same as input</option>
              <option value="jpg">JPG</option>
              <option value="png">PNG</option>
              <option value="webp">WebP</option>
            </select>
          </label>
          <label className="field">
            Quality (JPG/WebP: 20–95)
            <input
              type="number"
              min={20}
              max={95}
              value={Number(options.quality || 90)}
              onChange={(e) => update({ quality: Number(e.target.value) })}
            />
          </label>
          <div className="warning-box" style={{ marginTop: 0 }}>
            AI upscaling may change fine details. Check text and numbers.
          </div>
        </>
      )}
    </div>
  );
};

export const ToolWorkspacePreview: React.FC<ToolOptionsProps> = ({
  toolId,
  files,
  options,
  setOptions,
  onSwitchTool,
}) => {
  const firstPdf = files.find((f) => f.mime_type === "application/pdf");
  if (!firstPdf) return null;

  const update = (patch: Record<string, unknown>) =>
    setOptions((prev) => ({ ...prev, ...patch }));
  const selectedPages = (options.pages as number[] | undefined) || [];
  const togglePage = (p: number) => {
    const next = selectedPages.includes(p)
      ? selectedPages.filter((x) => x !== p)
      : [...selectedPages, p].sort((a, b) => a - b);
    update({ pages: next });
  };

  if (toolId === "edit") {
    return (
      <UnifiedPdfEditor
        fileId={firstPdf.id}
        onChange={({ edits, items }: { edits: TextEditOp[]; items: EditItem[] }) => update({ edits, items })}
        onSignatureFlag={(hasSig: boolean) => update({ has_signature: hasSig })}
        onSwitchToOcr={() => onSwitchTool?.("ocr")}
      />
    );
  }

  if (toolId === "redact" || toolId === "crop") {
    return (
      <PdfEditorCanvas
        fileId={firstPdf.id}
        mode={toolId as "edit" | "redact" | "crop"}
        onEditItemsChange={(items: EditItem[]) => update({ items })}
        onRedactBoxesChange={(boxes: RedactBox[]) => update({ boxes })}
        onCropBoxChange={(box, page) =>
          update({ box, pages: options.crop_all !== false ? undefined : [page] })
        }
      />
    );
  }

  return (
    <div style={{ marginTop: 18 }}>
      <strong style={{ fontSize: "0.92rem" }}>
        {toolId === "remove_pages" || toolId === "extract_pages" || toolId === "rotate"
          ? "Select pages"
          : "Page preview"}
      </strong>
      <PdfPreview
        fileId={firstPdf.id}
        selectable={toolId === "remove_pages" || toolId === "extract_pages" || toolId === "rotate"}
        selectedPages={selectedPages}
        onTogglePage={togglePage}
      />
    </div>
  );
};
