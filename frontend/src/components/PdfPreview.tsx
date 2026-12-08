import React, { useEffect, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { previewUrl } from "../api/client";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url
).toString();

export interface PageThumb {
  pageNumber: number;
  dataUrl: string;
  width: number;
  height: number;
}

interface PdfPreviewProps {
  fileId: string;
  selectable?: boolean;
  selectedPages?: number[];
  onTogglePage?: (pageNum: number) => void;
  onPagesLoaded?: (count: number) => void;
}

export const PdfPreview: React.FC<PdfPreviewProps> = ({
  fileId,
  selectable = false,
  selectedPages = [],
  onTogglePage,
  onPagesLoaded,
}) => {
  const [thumbs, setThumbs] = useState<PageThumb[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    setThumbs([]);

    async function load() {
      try {
        const doc = await pdfjsLib.getDocument({
          url: previewUrl(fileId),
          withCredentials: true,
        }).promise;
        if (cancelled) return;
        onPagesLoaded?.(doc.numPages);

        const maxRender = Math.min(doc.numPages, 30);
        const list: PageThumb[] = [];
        for (let p = 1; p <= maxRender; p++) {
          const page = await doc.getPage(p);
          const viewport = page.getViewport({ scale: 0.35 });
          const canvas = document.createElement("canvas");
          canvas.width = Math.max(1, Math.floor(viewport.width));
          canvas.height = Math.max(1, Math.floor(viewport.height));
          const ctx = canvas.getContext("2d");
          if (ctx) {
            await page.render({ canvasContext: ctx, viewport }).promise;
          }
          list.push({
            pageNumber: p,
            dataUrl: canvas.toDataURL("image/png"),
            width: viewport.width,
            height: viewport.height,
          });
          if (cancelled) return;
        }
        setThumbs(list);
      } catch {
        if (!cancelled) setError("Could not render PDF preview (file may be encrypted or damaged).");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [fileId]);

  if (loading) return <p style={{ color: "var(--muted)", fontSize: "0.9rem" }}>Loading preview...</p>;
  if (error) return <p style={{ color: "var(--muted)", fontSize: "0.9rem" }}>{error}</p>;

  return (
    <div className="thumb-grid">
      {thumbs.map((t) => {
        const isSelected = selectedPages.includes(t.pageNumber);
        return (
          <button
            key={t.pageNumber}
            type="button"
            className={`thumb-card ${isSelected ? "selected" : ""}`}
            onClick={() => selectable && onTogglePage?.(t.pageNumber)}
            style={{ cursor: selectable ? "pointer" : "default" }}
          >
            <img src={t.dataUrl} alt={`Page ${t.pageNumber}`} />
            <div style={{ fontSize: "0.8rem", marginTop: 4 }}>Page {t.pageNumber}</div>
          </button>
        );
      })}
    </div>
  );
};
