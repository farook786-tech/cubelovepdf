import { PDFDocument, StandardFonts, degrees, rgb } from "pdf-lib";
import * as pdfjsLib from "pdfjs-dist";
import { zipSync } from "fflate";
import type { JobRecord, UploadedFile } from "../api/client";

interface StoredBlob {
  blob: Blob;
  name: string;
  mime: string;
  objectUrl: string;
}

const blobStore = new Map<string, StoredBlob>();
const recentStore: JobRecord[] = [];
const cancelledJobs = new Set<string>();

function uid(): string {
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

function saveBlob(blob: Blob, name: string, mime: string): string {
  const id = uid();
  const objectUrl = URL.createObjectURL(blob);
  blobStore.set(id, { blob, name, mime, objectUrl });
  return id;
}

export function getStaticBlobUrl(fileId: string): string {
  return blobStore.get(fileId)?.objectUrl || "";
}

export async function staticUploadFile(file: File): Promise<UploadedFile> {
  const id = saveBlob(file, file.name, file.type || "application/octet-stream");
  const now = new Date().toISOString();
  return {
    id,
    display_name: file.name,
    mime_type: file.type || "application/octet-stream",
    size_bytes: file.size,
    storage_kind: "upload",
    created_at: now,
    expires_at: now,
  };
}

export function staticGetRecentJobs(): JobRecord[] {
  return [...recentStore];
}

export function staticDeleteJob(jobId: string): void {
  const idx = recentStore.findIndex((j) => j.id === jobId);
  if (idx >= 0) recentStore.splice(idx, 1);
}

export function staticCancelJob(jobId: string): void {
  cancelledJobs.add(jobId);
}

function hexToRgbNorm(hex: string): [number, number, number] {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return [0.1, 0.1, 0.1];
  const r = parseInt(clean.slice(0, 2), 16) / 255;
  const g = parseInt(clean.slice(2, 4), 16) / 255;
  const b = parseInt(clean.slice(4, 6), 16) / 255;
  return [r, g, b];
}

function parseRanges(spec: string, total: number): number[][] {
  const groups: number[][] = [];
  for (const raw of spec.split(",")) {
    const part = raw.trim();
    if (!part) continue;
    if (part.includes("-")) {
      const [a, b] = part.split("-").map((s) => parseInt(s.trim(), 10));
      if (!a || !b || a < 1 || b > total || a > b) throw new Error(`Invalid range: ${part}`);
      const arr: number[] = [];
      for (let i = a - 1; i < b; i++) arr.push(i);
      groups.push(arr);
    } else {
      const p = parseInt(part, 10);
      if (!p || p < 1 || p > total) throw new Error(`Invalid page: ${part}`);
      groups.push([p - 1]);
    }
  }
  if (groups.length === 0) throw new Error("Enter at least one valid page or range.");
  return groups;
}

async function loadImageElement(blob: Blob): Promise<HTMLImageElement> {
  const url = URL.createObjectURL(blob);
  try {
    return await new Promise<HTMLImageElement>((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("Could not decode image."));
      img.src = url;
    });
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function canvasToBlob(canvas: HTMLCanvasElement, mime: string, quality = 0.9): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (b) => (b ? resolve(b) : reject(new Error("Could not encode image."))),
      mime,
      quality
    );
  });
}

export async function runStaticJob(
  tool: string,
  inputFileIds: string[],
  options: Record<string, unknown>,
  onProgress: (ev: Partial<JobRecord>) => void
): Promise<JobRecord> {
  const jobId = uid();
  const now = new Date().toISOString();
  const job: JobRecord = {
    id: jobId,
    tool,
    status: "processing",
    progress: 10,
    message: "Processing in browser...",
    input_file_ids: inputFileIds,
    result_file_id: null,
    result_meta: {},
    created_at: now,
    expires_at: now,
  };
  recentStore.unshift(job);
  onProgress({ status: "processing", progress: 15, message: "Processing in browser..." });

  try {
    const inputs = inputFileIds.map((id) => {
      const item = blobStore.get(id);
      if (!item) throw new Error("Uploaded file not found in browser memory.");
      return item;
    });

    let outBlob: Blob;
    let outName = `${tool}-result.pdf`;
    let outMime = "application/pdf";
    const meta: Record<string, unknown> = {};

    if (tool === "merge") {
      if (inputs.length < 2) throw new Error("Please select at least 2 PDF files.");
      const merged = await PDFDocument.create();
      for (let i = 0; i < inputs.length; i++) {
        const src = await PDFDocument.load(await inputs[i].blob.arrayBuffer());
        const copied = await merged.copyPages(src, src.getPageIndices());
        copied.forEach((p) => merged.addPage(p));
        onProgress({ progress: 20 + Math.round(((i + 1) / inputs.length) * 70), message: `Merged ${i + 1}/${inputs.length}` });
      }
      outBlob = new Blob([new Uint8Array(await merged.save())], { type: "application/pdf" });
      outName = "merged.pdf";
    } else if (tool === "split") {
      const src = await PDFDocument.load(await inputs[0].blob.arrayBuffer());
      const total = src.getPageCount();
      const mode = String(options.mode || "each");
      let groups: number[][] = [];
      if (mode === "each") groups = Array.from({ length: total }, (_, i) => [i]);
      else if (mode === "every_n") {
        const n = Math.max(1, Number(options.every_n || 2));
        for (let i = 0; i < total; i += n) {
          groups.push(Array.from({ length: Math.min(n, total - i) }, (_, k) => i + k));
        }
      } else {
        groups = parseRanges(String(options.ranges || ""), total);
      }
      const filesMap: Record<string, Uint8Array> = {};
      for (let i = 0; i < groups.length; i++) {
        const part = await PDFDocument.create();
        const copied = await part.copyPages(src, groups[i]);
        copied.forEach((p) => part.addPage(p));
        filesMap[`part_${i + 1}.pdf`] = await part.save();
      }
      outBlob = new Blob([new Uint8Array(zipSync(filesMap))], { type: "application/zip" });
      outMime = "application/zip";
      outName = "split-pages.zip";
    } else if (tool === "remove_pages" || tool === "extract_pages") {
      const src = await PDFDocument.load(await inputs[0].blob.arrayBuffer());
      const total = src.getPageCount();
      const selected = new Set<number>((options.pages as number[] | undefined) || []);
      const keep =
        tool === "remove_pages"
          ? Array.from({ length: total }, (_, i) => i).filter((i) => !selected.has(i + 1))
          : Array.from(selected).map((p) => p - 1).filter((i) => i >= 0 && i < total);
      if (keep.length === 0) throw new Error("No pages selected to keep.");
      const out = await PDFDocument.create();
      const copied = await out.copyPages(src, keep);
      copied.forEach((p) => out.addPage(p));
      outBlob = new Blob([new Uint8Array(await out.save())], { type: "application/pdf" });
    } else if (tool === "organize") {
      const order = (options.page_order as Array<{ file_index: number; page: number }> | undefined) || [];
      if (order.length === 0) throw new Error("Specify page order JSON first.");
      const docs = await Promise.all(inputs.map(async (inp) => PDFDocument.load(await inp.blob.arrayBuffer())));
      const out = await PDFDocument.create();
      for (const item of order) {
        const src = docs[item.file_index || 0];
        if (!src) throw new Error("Invalid file index.");
        const [p] = await out.copyPages(src, [(item.page || 1) - 1]);
        out.addPage(p);
      }
      outBlob = new Blob([new Uint8Array(await out.save())], { type: "application/pdf" });
    } else if (tool === "rotate") {
      const doc = await PDFDocument.load(await inputs[0].blob.arrayBuffer());
      const angle = Number(options.angle || 90);
      const selected = new Set<number>((options.pages as number[] | undefined) || []);
      doc.getPages().forEach((p, idx) => {
        if (selected.size === 0 || selected.has(idx + 1)) {
          p.setRotation(degrees((p.getRotation().angle + angle) % 360));
        }
      });
      outBlob = new Blob([new Uint8Array(await doc.save())], { type: "application/pdf" });
    } else if (tool === "crop") {
      const doc = await PDFDocument.load(await inputs[0].blob.arrayBuffer());
      const box = (options.box as { x: number; y: number; width: number; height: number } | undefined) || {
        x: 0.05,
        y: 0.05,
        width: 0.9,
        height: 0.9,
      };
      const selected = new Set<number>((options.pages as number[] | undefined) || []);
      doc.getPages().forEach((p, idx) => {
        if (selected.size === 0 || selected.has(idx + 1)) {
          const { width: pw, height: ph } = p.getSize();
          const x = box.x * pw;
          const w = box.width * pw;
          const h = box.height * ph;
          const y = ph - (box.y * ph + h);
          p.setCropBox(x, y, w, h);
          p.setMediaBox(x, y, w, h);
        }
      });
      outBlob = new Blob([new Uint8Array(await doc.save())], { type: "application/pdf" });
    } else if (tool === "jpg_to_pdf") {
      const out = await PDFDocument.create();
      const orient = String(options.orientation || "portrait");
      const margin = Number(options.margin_pt ?? 24);
      const pw = orient === "landscape" ? 841.89 : 595.28;
      const ph = orient === "landscape" ? 595.28 : 841.89;
      for (const inp of inputs) {
        const im = await loadImageElement(inp.blob);
        const canvas = document.createElement("canvas");
        canvas.width = im.naturalWidth;
        canvas.height = im.naturalHeight;
        canvas.getContext("2d")!.drawImage(im, 0, 0);
        const jpgBlob = await canvasToBlob(canvas, "image/jpeg", 0.9);
        const embedded = await out.embedJpg(await jpgBlob.arrayBuffer());
        const page = out.addPage([pw, ph]);
        const scale = Math.min((pw - 2 * margin) / embedded.width, (ph - 2 * margin) / embedded.height);
        const dw = embedded.width * scale;
        const dh = embedded.height * scale;
        page.drawImage(embedded, { x: (pw - dw) / 2, y: (ph - dh) / 2, width: dw, height: dh });
      }
      outBlob = new Blob([new Uint8Array(await out.save())], { type: "application/pdf" });
    } else if (tool === "pdf_to_jpg") {
      const data = await inputs[0].blob.arrayBuffer();
      const doc = await pdfjsLib.getDocument({ data }).promise;
      const q = Math.max(0.2, Math.min(0.95, Number(options.quality || 85) / 100));
      if (doc.numPages === 1) {
        const page = await doc.getPage(1);
        const vp = page.getViewport({ scale: 2 });
        const canvas = document.createElement("canvas");
        canvas.width = vp.width;
        canvas.height = vp.height;
        await page.render({ canvasContext: canvas.getContext("2d")!, viewport: vp }).promise;
        outBlob = await canvasToBlob(canvas, "image/jpeg", q);
        outMime = "image/jpeg";
        outName = "page_1.jpg";
      } else {
        const filesMap: Record<string, Uint8Array> = {};
        for (let p = 1; p <= doc.numPages; p++) {
          const page = await doc.getPage(p);
          const vp = page.getViewport({ scale: 2 });
          const canvas = document.createElement("canvas");
          canvas.width = vp.width;
          canvas.height = vp.height;
          await page.render({ canvasContext: canvas.getContext("2d")!, viewport: vp }).promise;
          const b = await canvasToBlob(canvas, "image/jpeg", q);
          filesMap[`page_${String(p).padStart(3, "0")}.jpg`] = new Uint8Array(await b.arrayBuffer());
        }
        outBlob = new Blob([new Uint8Array(zipSync(filesMap))], { type: "application/zip" });
        outMime = "application/zip";
        outName = "pages.zip";
      }
    } else if (tool === "compress") {
      const inp = inputs[0];
      const level = String(options.level || "medium");
      const rawQ = options.quality;
      const customQ = rawQ !== undefined && rawQ !== "" && !Number.isNaN(Number(rawQ))
        ? Math.max(10, Math.min(95, Number(rawQ)))
        : null;
      meta.before_bytes = inp.blob.size;
      if (inp.mime === "application/pdf") {
        const doc = await PDFDocument.load(await inp.blob.arrayBuffer());
        const saved = new Blob([new Uint8Array(await doc.save({ useObjectStreams: true }))], {
          type: "application/pdf",
        });
        outBlob = saved.size < inp.blob.size ? saved : inp.blob;
        outName = "compressed.pdf";
      } else {
        const im = await loadImageElement(inp.blob);
        const maxDim =
          customQ !== null
            ? Math.round(900 + (customQ / 95) * 1800)
            : level === "low"
            ? 2400
            : level === "medium"
            ? 1600
            : 1100;
        const q = customQ !== null ? customQ / 100 : level === "low" ? 0.85 : level === "medium" ? 0.65 : 0.45;
        const scale = Math.min(1, maxDim / Math.max(im.naturalWidth, im.naturalHeight));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(im.naturalWidth * scale));
        canvas.height = Math.max(1, Math.round(im.naturalHeight * scale));
        canvas.getContext("2d")!.drawImage(im, 0, 0, canvas.width, canvas.height);
        const targetMime = inp.mime === "image/png" ? "image/png" : inp.mime === "image/webp" ? "image/webp" : "image/jpeg";
        const compressed = await canvasToBlob(canvas, targetMime, q);
        outBlob = compressed.size < inp.blob.size ? compressed : inp.blob;
        outMime = targetMime;
        outName = inp.name;
      }
      meta.after_bytes = outBlob.size;
    } else if (tool === "page_numbers") {
      const doc = await PDFDocument.load(await inputs[0].blob.arrayBuffer());
      const font = await doc.embedFont(StandardFonts.Helvetica);
      const pos = String(options.position || "bottom-center");
      const fmt = String(options.format || "1");
      const start = Number(options.start_number || 1);
      const pages = doc.getPages();
      pages.forEach((p, idx) => {
        const { width, height } = p.getSize();
        const num = start + idx;
        const tot = start + pages.length - 1;
        const label =
          fmt === "page_n"
            ? `Page ${num}`
            : fmt === "n_of_total"
            ? `${num} / ${tot}`
            : fmt === "page_n_of_total"
            ? `Page ${num} of ${tot}`
            : `${num}`;
        const tw = font.widthOfTextAtSize(label, 11);
        const y = pos.startsWith("bottom") ? 24 : height - 30;
        const x = pos.endsWith("left") ? 28 : pos.endsWith("right") ? width - tw - 28 : (width - tw) / 2;
        p.drawText(label, { x, y, size: 11, font, color: rgb(0.15, 0.15, 0.15) });
      });
      outBlob = new Blob([new Uint8Array(await doc.save())], { type: "application/pdf" });
    } else if (tool === "watermark") {
      const doc = await PDFDocument.load(await inputs[0].blob.arrayBuffer());
      const font = await doc.embedFont(StandardFonts.HelveticaBold);
      const text = String(options.text || "CONFIDENTIAL");
      const opacity = Math.max(0.05, Math.min(1, Number(options.opacity ?? 0.25)));
      const angle = Number(options.angle ?? 45);
      const pos = String(options.position || "center");

      let embeddedImg: Awaited<ReturnType<PDFDocument["embedPng"]>> | null = null;
      if (inputs.length >= 2) {
        const wmFile = inputs[1];
        if (wmFile.mime === "image/jpeg") {
          embeddedImg = await doc.embedJpg(await wmFile.blob.arrayBuffer());
        } else if (wmFile.mime === "image/png") {
          embeddedImg = await doc.embedPng(await wmFile.blob.arrayBuffer());
        } else {
          const im = await loadImageElement(wmFile.blob);
          const c = document.createElement("canvas");
          c.width = im.naturalWidth;
          c.height = im.naturalHeight;
          c.getContext("2d")!.drawImage(im, 0, 0);
          const pngBlob = await canvasToBlob(c, "image/png");
          embeddedImg = await doc.embedPng(await pngBlob.arrayBuffer());
        }
      }

      doc.getPages().forEach((p) => {
        const { width, height } = p.getSize();
        if (embeddedImg) {
          const maxWmW = width * 0.35;
          const scale = Math.min(1, maxWmW / embeddedImg.width);
          const wmW = embeddedImg.width * scale;
          const wmH = embeddedImg.height * scale;
          const x =
            pos.endsWith("left")
              ? 36
              : pos.endsWith("right")
              ? width - wmW - 36
              : (width - wmW) / 2;
          const y =
            pos.startsWith("top")
              ? height - wmH - 36
              : pos.startsWith("bottom")
              ? 36
              : (height - wmH) / 2;
          p.drawImage(embeddedImg, { x, y, width: wmW, height: wmH, opacity, rotate: degrees(angle) });
        } else {
          const fsize = 40;
          const tw = font.widthOfTextAtSize(text, fsize);
          const x =
            pos.endsWith("left")
              ? 36
              : pos.endsWith("right")
              ? Math.max(36, width - tw - 36)
              : Math.max(36, (width - tw) / 2);
          const y =
            pos.startsWith("top")
              ? height - 72
              : pos.startsWith("bottom")
              ? 48
              : height * 0.45;
          p.drawText(text, {
            x,
            y,
            size: fsize,
            font,
            color: rgb(0.25, 0.25, 0.25),
            opacity,
            rotate: degrees(angle),
          });
        }
      });
      outBlob = new Blob([new Uint8Array(await doc.save())], { type: "application/pdf" });
    } else if (tool === "edit") {
      const doc = await PDFDocument.load(await inputs[0].blob.arrayBuffer());
      const font = await doc.embedFont(StandardFonts.Helvetica);
      const items = (options.items as Array<Record<string, unknown>> | undefined) || [];
      const pages = doc.getPages();
      for (const it of items) {
        const p = pages[Number(it.page || 1) - 1];
        if (!p) continue;
        const { width: pw, height: ph } = p.getSize();
        const [r, g, b] = hexToRgbNorm(String(it.color || "#dc2626"));
        if (it.type === "text") {
          p.drawText(String(it.text || ""), {
            x: Number(it.x || 0.1) * pw,
            y: ph - Number(it.y || 0.1) * ph - 14,
            size: Number(it.fontSize || 16),
            font,
            color: rgb(r, g, b),
          });
        } else if (it.type === "rect" || it.type === "highlight") {
          const w = Number(it.width || 0.2) * pw;
          const h = Number(it.height || 0.05) * ph;
          const x = Number(it.x || 0.1) * pw;
          const y = ph - (Number(it.y || 0.1) * ph + h);
          p.drawRectangle({
            x,
            y,
            width: w,
            height: h,
            color: it.type === "highlight" ? rgb(r, g, b) : undefined,
            opacity: it.type === "highlight" ? 0.35 : 1,
            borderColor: it.type === "rect" ? rgb(r, g, b) : undefined,
            borderWidth: it.type === "rect" ? 2 : 0,
          });
        } else if (it.type === "circle") {
          const w = Number(it.width || 0.15) * pw;
          const h = Number(it.height || 0.15) * ph;
          const x = Number(it.x || 0.1) * pw + w / 2;
          const y = ph - (Number(it.y || 0.1) * ph + h / 2);
          p.drawEllipse({ x, y, xScale: w / 2, yScale: h / 2, borderColor: rgb(r, g, b), borderWidth: 2 });
        } else if (it.type === "draw" && Array.isArray(it.points)) {
          const pts = it.points as [number, number][];
          for (let i = 1; i < pts.length; i++) {
            p.drawLine({
              start: { x: pts[i - 1][0] * pw, y: ph - pts[i - 1][1] * ph },
              end: { x: pts[i][0] * pw, y: ph - pts[i][1] * ph },
              thickness: 2.5,
              color: rgb(r, g, b),
            });
          }
        }
      }
      outBlob = new Blob([new Uint8Array(await doc.save())], { type: "application/pdf" });
    } else if (tool === "redact") {
      const boxes = (options.boxes as Array<{ page: number; x: number; y: number; width: number; height: number }> | undefined) || [];
      if (boxes.length === 0) throw new Error("Draw at least one redaction box first.");
      const srcBytes = await inputs[0].blob.arrayBuffer();
      const jsDoc = await pdfjsLib.getDocument({ data: srcBytes }).promise;
      const outDoc = await PDFDocument.create();
      for (let p = 1; p <= jsDoc.numPages; p++) {
        const pageBoxes = boxes.filter((b) => b.page === p);
        const jsPage = await jsDoc.getPage(p);
        const vp = jsPage.getViewport({ scale: 2 });
        const canvas = document.createElement("canvas");
        canvas.width = vp.width;
        canvas.height = vp.height;
        const ctx = canvas.getContext("2d")!;
        await jsPage.render({ canvasContext: ctx, viewport: vp }).promise;
        ctx.fillStyle = "#000000";
        for (const b of pageBoxes) {
          ctx.fillRect(b.x * canvas.width, b.y * canvas.height, b.width * canvas.width, b.height * canvas.height);
        }
        const pngBlob = await canvasToBlob(canvas, "image/png", 1);
        const embedded = await outDoc.embedPng(await pngBlob.arrayBuffer());
        const outPage = outDoc.addPage([vp.width / 2, vp.height / 2]);
        outPage.drawImage(embedded, { x: 0, y: 0, width: vp.width / 2, height: vp.height / 2 });
      }
      outBlob = new Blob([new Uint8Array(await outDoc.save())], { type: "application/pdf" });
    } else if (tool === "upscale") {
      const scale = Math.max(1.1, Math.min(8, Number(options.scale ?? 2)));
      const outFmt = String(options.output_format || "same");
      const q = Math.max(0.2, Math.min(0.95, Number(options.quality || 90) / 100));
      const upscaleOne = async (inp: StoredBlob) => {
        const im = await loadImageElement(inp.blob);
        const aw = Math.max(1, Math.round(im.naturalWidth * scale));
        const ah = Math.max(1, Math.round(im.naturalHeight * scale));
        const canvas = document.createElement("canvas");
        canvas.width = aw;
        canvas.height = ah;
        const ctx = canvas.getContext("2d")!;
        ctx.imageSmoothingEnabled = true;
        ctx.imageSmoothingQuality = "high";
        const targetMime =
          outFmt === "jpg"
            ? "image/jpeg"
            : outFmt === "png"
            ? "image/png"
            : outFmt === "webp"
            ? "image/webp"
            : inp.mime === "image/png" || inp.mime === "image/webp"
            ? inp.mime
            : "image/jpeg";
        if (targetMime === "image/jpeg") {
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(0, 0, aw, ah);
        }
        ctx.drawImage(im, 0, 0, aw, ah);
        const b = await canvasToBlob(canvas, targetMime, q);
        return { blob: b, mime: targetMime, bw: im.naturalWidth, bh: im.naturalHeight, aw, ah };
      };

      if (inputs.length === 1) {
        const res = await upscaleOne(inputs[0]);
        outBlob = res.blob;
        outMime = res.mime;
        const ext = outMime === "image/png" ? ".png" : outMime === "image/webp" ? ".webp" : ".jpg";
        outName = `upscaled_${scale}x${ext}`;
        meta.before_width = res.bw;
        meta.before_height = res.bh;
        meta.after_width = res.aw;
        meta.after_height = res.ah;
        meta.before_bytes = inputs[0].blob.size;
        meta.after_bytes = outBlob.size;
      } else {
        const filesMap: Record<string, Uint8Array> = {};
        for (let i = 0; i < inputs.length; i++) {
          const res = await upscaleOne(inputs[i]);
          const ext = res.mime === "image/png" ? ".png" : res.mime === "image/webp" ? ".webp" : ".jpg";
          filesMap[`image_${i + 1}_${scale}x${ext}`] = new Uint8Array(await res.blob.arrayBuffer());
        }
        outBlob = new Blob([new Uint8Array(zipSync(filesMap))], { type: "application/zip" });
        outMime = "application/zip";
        outName = `upscaled_${scale}x.zip`;
      }
    } else {
      throw new Error("This tool requires the self-hosted server and is not available in browser-only mode.");
    }

    if (cancelledJobs.has(jobId)) {
      job.status = "cancelled";
      job.message = "Cancelled";
      onProgress({ status: "cancelled", message: "Cancelled" });
      return job;
    }

    const resId = saveBlob(outBlob, outName, outMime);
    job.status = "done";
    job.progress = 100;
    job.message = "Done";
    job.result_file_id = resId;
    job.result_name = outName;
    job.result_size = outBlob.size;
    job.result_mime = outMime;
    job.result_meta = meta;
    onProgress({
      status: "done",
      progress: 100,
      message: "Done",
      result_file_id: resId,
      result_meta: meta,
    });
    return job;
  } catch (err) {
    const msg = err instanceof Error ? err.message : "Processing failed";
    job.status = "failed";
    job.progress = 100;
    job.message = msg;
    onProgress({ status: "failed", progress: 100, message: msg });
    return job;
  }
}
