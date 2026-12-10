import { PDFDocument, StandardFonts, degrees, rgb } from "pdf-lib";
import * as pdfjsLib from "pdfjs-dist";
import { unzipSync, zipSync } from "fflate";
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
const RECENT_LS_KEY = "cubelovepdf_static_recent_v1";
const IDB_NAME = "cubelovepdf_static_blobs_v1";
const IDB_STORE = "blobs";
let hydrated = false;

function openBlobDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => {
        if (!req.result.objectStoreNames.contains(IDB_STORE)) {
          req.result.createObjectStore(IDB_STORE);
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function persistBlobIdb(id: string, blob: Blob, name: string, mime: string): Promise<void> {
  const db = await openBlobDb();
  if (!db) return;
  try {
    const tx = db.transaction(IDB_STORE, "readwrite");
    tx.objectStore(IDB_STORE).put({ blob, name, mime }, id);
  } catch {
    // ignore quota/private-mode errors
  }
}

async function deleteBlobIdb(id: string): Promise<void> {
  const db = await openBlobDb();
  if (!db) return;
  try {
    const tx = db.transaction(IDB_STORE, "readwrite");
    tx.objectStore(IDB_STORE).delete(id);
  } catch {
    // ignore
  }
}

function syncRecentLocalStorage(): void {
  try {
    localStorage.setItem(RECENT_LS_KEY, JSON.stringify(recentStore.slice(0, 50)));
  } catch {
    // ignore
  }
}

async function ensureHydrated(): Promise<void> {
  if (hydrated) return;
  hydrated = true;
  try {
    const raw = localStorage.getItem(RECENT_LS_KEY);
    if (!raw) return;
    const parsed = JSON.parse(raw) as JobRecord[];
    const now = Date.now();
    const valid = parsed.filter((j) => !j.expires_at || new Date(j.expires_at).getTime() > now);
    recentStore.splice(0, recentStore.length, ...valid);
    const db = await openBlobDb();
    if (db) {
      await Promise.all(
        valid.map(
          (j) =>
            new Promise<void>((resolve) => {
              if (!j.result_file_id) return resolve();
              try {
                const tx = db.transaction(IDB_STORE, "readonly");
                const req = tx.objectStore(IDB_STORE).get(j.result_file_id);
                req.onsuccess = () => {
                  const rec = req.result as { blob: Blob; name: string; mime: string } | undefined;
                  if (rec?.blob) {
                    blobStore.set(j.result_file_id!, {
                      blob: rec.blob,
                      name: rec.name,
                      mime: rec.mime,
                      objectUrl: URL.createObjectURL(rec.blob),
                    });
                  }
                  resolve();
                };
                req.onerror = () => resolve();
              } catch {
                resolve();
              }
            })
        )
      );
    }
  } catch {
    // ignore corrupt storage
  }
}

function uid(): string {
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

function saveBlob(blob: Blob, name: string, mime: string, persist = false): string {
  const id = uid();
  const objectUrl = URL.createObjectURL(blob);
  blobStore.set(id, { blob, name, mime, objectUrl });
  if (persist) {
    void persistBlobIdb(id, blob, name, mime);
  }
  return id;
}

export function getStaticBlobUrl(fileId: string): string {
  return blobStore.get(fileId)?.objectUrl || "";
}

export async function staticUploadFile(file: File): Promise<UploadedFile> {
  const id = saveBlob(file, file.name, file.type || "application/octet-stream", false);
  const now = new Date();
  const exp = new Date(now.getTime() + 5 * 24 * 60 * 60 * 1000);
  return {
    id,
    display_name: file.name,
    mime_type: file.type || "application/octet-stream",
    size_bytes: file.size,
    storage_kind: "upload",
    created_at: now.toISOString(),
    expires_at: exp.toISOString(),
  };
}

export async function staticGetRecentJobs(): Promise<JobRecord[]> {
  await ensureHydrated();
  return [...recentStore];
}

export function staticDeleteJob(jobId: string): void {
  const idx = recentStore.findIndex((j) => j.id === jobId);
  if (idx >= 0) {
    const [removed] = recentStore.splice(idx, 1);
    if (removed?.result_file_id) {
      blobStore.delete(removed.result_file_id);
      void deleteBlobIdb(removed.result_file_id);
    }
    syncRecentLocalStorage();
  }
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

async function readBlobText(blob: Blob): Promise<string> {
  if (typeof blob.text === "function") return blob.text();
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(new Error("Could not read file text."));
    reader.readAsText(blob);
  });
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
  const nowDate = new Date();
  const now = nowDate.toISOString();
  const exp = new Date(nowDate.getTime() + 5 * 24 * 60 * 60 * 1000).toISOString();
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
    expires_at: exp,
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
      const rawTkb = options.target_kb;
      const targetBytes =
        rawTkb !== undefined && rawTkb !== "" && Number(rawTkb) > 0
          ? Math.max(2048, Math.round(Number(rawTkb) * 1024))
          : null;
      const rawQ = options.quality;
      const customQ =
        rawQ !== undefined && rawQ !== "" && !Number.isNaN(Number(rawQ))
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
        const targetMime = inp.mime === "image/png" ? "image/png" : inp.mime === "image/webp" ? "image/webp" : "image/jpeg";
        let compressed: Blob | null = null;
        if (targetBytes !== null) {
          let bestUnder: Blob | null = null;
          let smallest: Blob | null = null;
          for (const scale of [1.0, 0.85, 0.7, 0.55, 0.4, 0.25]) {
            const canvas = document.createElement("canvas");
            canvas.width = Math.max(32, Math.round(im.naturalWidth * scale));
            canvas.height = Math.max(32, Math.round(im.naturalHeight * scale));
            canvas.getContext("2d")!.drawImage(im, 0, 0, canvas.width, canvas.height);
            let lo = 0.1;
            let hi = 0.95;
            for (let step = 0; step < 6; step++) {
              const mid = (lo + hi) / 2;
              const b = await canvasToBlob(canvas, targetMime, mid);
              if (!smallest || b.size < smallest.size) smallest = b;
              if (b.size <= targetBytes) {
                if (!bestUnder || b.size > bestUnder.size) bestUnder = b;
                lo = mid;
              } else {
                hi = mid;
              }
            }
            if (bestUnder) break;
          }
          compressed = bestUnder || smallest || inp.blob;
        } else {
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
          compressed = await canvasToBlob(canvas, targetMime, q);
        }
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
      const edits = (options.edits as Array<Record<string, unknown>> | undefined) || [];
      if (items.length === 0 && edits.length === 0) throw new Error("Add at least one text edit, patch, or annotation first.");
      const pages = doc.getPages();
      const boldFont = await doc.embedFont(StandardFonts.HelveticaBold);
      // Same order as the server: patches under the new text, other annotations on top
      const split = items.reduce((last, it, i) => (it.type === "erase" ? i + 1 : last), 0);
      const drawItems = (list: Array<Record<string, unknown>>) => {
      for (const it of list) {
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
        } else if (it.type === "erase") {
          const w = Number(it.width || 0.2) * pw;
          const h = Number(it.height || 0.05) * ph;
          const x = Number(it.x || 0.1) * pw;
          const y = ph - (Number(it.y || 0.1) * ph + h);
          const fill = it.color === "auto" ? rgb(1, 1, 1) : rgb(r, g, b);
          p.drawRectangle({ x, y, width: w, height: h, color: fill });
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
      };
      drawItems(items.slice(0, split));
      // Text typed with "Add text" / "Replace Area"
      for (const ed of edits) {
        const text = String(ed.new_text || "");
        const p = pages[Number(ed.page || 1) - 1];
        if (!p || !text) continue;
        const { width: pw, height: ph } = p.getSize();
        if (String(ed.old_text || "")) {
          p.drawRectangle({
            x: Number(ed.orig_x || 0) * pw,
            y: ph - (Number(ed.orig_y || 0) + Number(ed.orig_height || 0)) * ph,
            width: Number(ed.orig_width || 0) * pw,
            height: Number(ed.orig_height || 0) * ph,
            color: rgb(1, 1, 1),
          });
        }
        const size = Math.max(6, Math.min(Number(ed.size || 14), 96));
        const [r, g, b] = hexToRgbNorm(String(ed.color || "#111827"));
        const f = ed.bold ? boldFont : font;
        text.replace(/\r\n/g, "\n").split("\n").forEach((line, i) => {
          try {
            p.drawText(line, {
              x: Number(ed.new_x ?? ed.orig_x ?? 0.1) * pw,
              y: ph - Number(ed.new_y ?? ed.orig_y ?? 0.1) * ph - size - i * size * 1.25,
              size,
              font: f,
              color: rgb(r, g, b),
            });
          } catch {
            throw new Error("Browser-only mode can only add English letters. Use the server version for Tamil or other scripts.");
          }
        });
      }
      drawItems(items.slice(split));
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
    } else if (
      tool === "jpg_to_png" ||
      tool === "png_to_jpg" ||
      tool === "jpg_to_webp" ||
      tool === "png_to_webp" ||
      tool === "webp_to_jpg" ||
      tool === "webp_to_png" ||
      tool === "avif_to_jpg" ||
      tool === "svg_to_png"
    ) {
      const inp = inputs[0];
      const im = await loadImageElement(inp.blob);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, im.naturalWidth || 800);
      canvas.height = Math.max(1, im.naturalHeight || 600);
      const ctx = canvas.getContext("2d")!;
      const targetExt = tool.split("_to_")[1];
      const targetMime =
        targetExt === "png" ? "image/png" : targetExt === "webp" ? "image/webp" : "image/jpeg";
      if (targetMime === "image/jpeg") {
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
      }
      ctx.drawImage(im, 0, 0, canvas.width, canvas.height);
      outBlob = await canvasToBlob(canvas, targetMime, 0.92);
      outMime = targetMime;
      outName = `${inp.name.replace(/\.[^.]+$/, "")}.${targetExt}`;
    } else if (tool === "png_to_ico") {
      const im = await loadImageElement(inputs[0].blob);
      const size = Math.min(256, Math.max(16, Math.max(im.naturalWidth, im.naturalHeight)));
      const canvas = document.createElement("canvas");
      canvas.width = size;
      canvas.height = size;
      canvas.getContext("2d")!.drawImage(im, 0, 0, size, size);
      const pngBlob = await canvasToBlob(canvas, "image/png", 1);
      const pngBytes = new Uint8Array(await pngBlob.arrayBuffer());
      const ico = new Uint8Array(22 + pngBytes.length);
      const dv = new DataView(ico.buffer);
      dv.setUint16(0, 0, true);
      dv.setUint16(2, 1, true);
      dv.setUint16(4, 1, true);
      ico[6] = size === 256 ? 0 : size;
      ico[7] = size === 256 ? 0 : size;
      dv.setUint16(10, 1, true);
      dv.setUint16(12, 32, true);
      dv.setUint32(14, pngBytes.length, true);
      dv.setUint32(18, 22, true);
      ico.set(pngBytes, 22);
      outBlob = new Blob([ico], { type: "image/x-icon" });
      outMime = "image/x-icon";
      outName = `${inputs[0].name.replace(/\.[^.]+$/, "")}.ico`;
    } else if (tool === "resize_image") {
      const inp = inputs[0];
      const im = await loadImageElement(inp.blob);
      const reqW = Number(options.width || 0);
      const reqH = Number(options.height || 0);
      const keep = options.maintain_aspect !== false;
      let tw = reqW > 0 ? reqW : im.naturalWidth;
      let th = reqH > 0 ? reqH : im.naturalHeight;
      if (keep && reqW > 0 && reqH <= 0) {
        th = Math.max(1, Math.round((im.naturalHeight * reqW) / im.naturalWidth));
      } else if (keep && reqH > 0 && reqW <= 0) {
        tw = Math.max(1, Math.round((im.naturalWidth * reqH) / im.naturalHeight));
      }
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(tw));
      canvas.height = Math.max(1, Math.round(th));
      const ctx = canvas.getContext("2d")!;
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      const targetMime = inp.mime === "image/png" || inp.mime === "image/webp" ? inp.mime : "image/jpeg";
      if (targetMime === "image/jpeg") {
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
      }
      ctx.drawImage(im, 0, 0, canvas.width, canvas.height);
      outBlob = await canvasToBlob(canvas, targetMime, 0.92);
      outMime = targetMime;
      outName = `resized_${inp.name}`;
    } else if (tool === "pdf_to_png") {
      const bytes = await inputs[0].blob.arrayBuffer();
      const doc = await pdfjsLib.getDocument({ data: bytes }).promise;
      const filesMap: Record<string, Uint8Array> = {};
      let singleBlob: Blob | null = null;
      for (let i = 1; i <= doc.numPages; i++) {
        const page = await doc.getPage(i);
        const vp = page.getViewport({ scale: 2 });
        const canvas = document.createElement("canvas");
        canvas.width = vp.width;
        canvas.height = vp.height;
        await page.render({ canvasContext: canvas.getContext("2d")!, viewport: vp }).promise;
        const b = await canvasToBlob(canvas, "image/png", 1);
        if (doc.numPages === 1) singleBlob = b;
        filesMap[`page_${String(i).padStart(3, "0")}.png`] = new Uint8Array(await b.arrayBuffer());
      }
      if (singleBlob) {
        outBlob = singleBlob;
        outMime = "image/png";
        outName = "page_1.png";
      } else {
        outBlob = new Blob([new Uint8Array(zipSync(filesMap))], { type: "application/zip" });
        outMime = "application/zip";
        outName = "pages_png.zip";
      }
    } else if (tool === "pdf_to_txt" || tool === "pdf_to_markdown" || tool === "pdf_to_html") {
      const bytes = await inputs[0].blob.arrayBuffer();
      const doc = await pdfjsLib.getDocument({ data: bytes }).promise;
      const pageTexts: string[] = [];
      for (let i = 1; i <= doc.numPages; i++) {
        const page = await doc.getPage(i);
        const tc = await page.getTextContent();
        const text = tc.items.map((it) => ("str" in it ? it.str : "")).join(" ").replace(/\s+/g, " ").trim();
        pageTexts.push(text);
      }
      if (tool === "pdf_to_txt") {
        outBlob = new Blob([pageTexts.join("\n\n")], { type: "text/plain;charset=utf-8" });
        outMime = "text/plain";
        outName = "extracted.txt";
      } else if (tool === "pdf_to_markdown") {
        const md = pageTexts.map((t, idx) => `## Page ${idx + 1}\n\n${t}`).join("\n\n");
        outBlob = new Blob([md], { type: "text/markdown;charset=utf-8" });
        outMime = "text/markdown";
        outName = "extracted.md";
      } else {
        const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        const body = pageTexts.map((t, idx) => `<section><h2>Page ${idx + 1}</h2><p>${esc(t)}</p></section>`).join("\n");
        outBlob = new Blob([`<!doctype html><html><body>${body}</body></html>`], { type: "text/html;charset=utf-8" });
        outMime = "text/html";
        outName = "extracted.html";
      }
    } else if (tool === "txt_to_pdf" || tool === "csv_to_pdf" || tool === "rtf_to_pdf") {
      let raw = await readBlobText(inputs[0].blob);
      if (tool === "rtf_to_pdf") {
        raw = raw
          .replace(/\\par[d]?/g, "\n")
          .replace(/\\'([0-9a-fA-F]{2})/g, (_, h) => String.fromCharCode(parseInt(h, 16)))
          .replace(/\\[a-zA-Z]+-?\d* ?/g, "")
          .replace(/[{}]/g, "");
      }
      const doc = await PDFDocument.create();
      const font = await doc.embedFont(StandardFonts.Helvetica);
      const fontSize = 11;
      const lineH = 15;
      const margin = 48;
      const pageW = 595;
      const pageH = 842;
      let page = doc.addPage([pageW, pageH]);
      let y = pageH - margin;
      for (const rawLine of raw.replace(/\r\n/g, "\n").split("\n")) {
        const safe = rawLine.replace(/[^\x20-\x7E]/g, " ");
        const chunks = safe.match(/.{1,85}/g) || [""];
        for (const ch of chunks) {
          if (y < margin) {
            page = doc.addPage([pageW, pageH]);
            y = pageH - margin;
          }
          page.drawText(ch, { x: margin, y, size: fontSize, font, color: rgb(0.1, 0.1, 0.1) });
          y -= lineH;
        }
      }
      outBlob = new Blob([new Uint8Array(await doc.save())], { type: "application/pdf" });
      outName = `${inputs[0].name.replace(/\.[^.]+$/, "")}.pdf`;
    } else if (tool === "json_to_csv" || tool === "csv_to_json") {
      const txt = await readBlobText(inputs[0].blob);
      if (tool === "json_to_csv") {
        const data = JSON.parse(txt);
        const rows = Array.isArray(data) ? data : [data];
        const keys = Array.from(new Set(rows.flatMap((r) => (r && typeof r === "object" ? Object.keys(r) : []))));
        const escCsv = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
        const lines = [keys.map(escCsv).join(","), ...rows.map((r) => keys.map((k) => escCsv(r?.[k])).join(","))];
        outBlob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
        outMime = "text/csv";
        outName = "converted.csv";
      } else {
        const lines = txt.replace(/\r\n/g, "\n").split("\n").filter((l) => l.trim());
        const parseCsvLine = (l: string) => {
          const out: string[] = [];
          let cur = "";
          let inQ = false;
          for (let i = 0; i < l.length; i++) {
            const c = l[i];
            if (c === '"') {
              if (inQ && l[i + 1] === '"') { cur += '"'; i++; } else inQ = !inQ;
            } else if (c === "," && !inQ) { out.push(cur); cur = ""; } else cur += c;
          }
          out.push(cur);
          return out;
        };
        const headers = parseCsvLine(lines[0] || "");
        const objs = lines.slice(1).map((l) => {
          const vals = parseCsvLine(l);
          const o: Record<string, string> = {};
          headers.forEach((h, i) => { o[h] = vals[i] ?? ""; });
          return o;
        });
        outBlob = new Blob([JSON.stringify(objs, null, 2)], { type: "application/json;charset=utf-8" });
        outMime = "application/json";
        outName = "converted.json";
      }
    } else if (tool === "json_to_xml" || tool === "xml_to_json") {
      const txt = await readBlobText(inputs[0].blob);
      if (tool === "json_to_xml") {
        const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        const toXml = (val: unknown, tag: string): string => {
          if (Array.isArray(val)) return val.map((v) => toXml(v, tag)).join("");
          if (val && typeof val === "object") {
            const inner = Object.entries(val as Record<string, unknown>).map(([k, v]) => toXml(v, k.replace(/[^a-zA-Z0-9_-]/g, "_"))).join("");
            return `<${tag}>${inner}</${tag}>`;
          }
          return `<${tag}>${esc(String(val ?? ""))}</${tag}>`;
        };
        outBlob = new Blob([`<?xml version="1.0" encoding="UTF-8"?>\n${toXml(JSON.parse(txt), "root")}`], { type: "application/xml" });
        outMime = "application/xml";
        outName = "converted.xml";
      } else {
        const xmlDoc = new DOMParser().parseFromString(txt, "application/xml");
        const nodeToObj = (el: Element): unknown => {
          const children = Array.from(el.children);
          if (children.length === 0) return el.textContent ?? "";
          const res: Record<string, unknown> = {};
          for (const ch of children) {
            const val = nodeToObj(ch);
            if (ch.tagName in res) {
              const cur = res[ch.tagName];
              res[ch.tagName] = Array.isArray(cur) ? [...cur, val] : [cur, val];
            } else {
              res[ch.tagName] = val;
            }
          }
          return res;
        };
        outBlob = new Blob([JSON.stringify(nodeToObj(xmlDoc.documentElement), null, 2)], { type: "application/json" });
        outMime = "application/json";
        outName = "converted.json";
      }
    } else if (tool === "md_to_html" || tool === "html_to_md") {
      const txt = await readBlobText(inputs[0].blob);
      if (tool === "md_to_html") {
        const html = txt
          .replace(/^### (.+)$/gm, "<h3>$1</h3>")
          .replace(/^## (.+)$/gm, "<h2>$1</h2>")
          .replace(/^# (.+)$/gm, "<h1>$1</h1>")
          .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
          .replace(/\*(.+?)\*/g, "<em>$1</em>")
          .replace(/`([^`]+)`/g, "<code>$1</code>")
          .replace(/\n\n+/g, "</p><p>");
        outBlob = new Blob([`<!doctype html><html><body><p>${html}</p></body></html>`], { type: "text/html" });
        outMime = "text/html";
        outName = "converted.html";
      } else {
        const doc = new DOMParser().parseFromString(txt, "text/html");
        const md = (doc.body.textContent || "").replace(/\n{3,}/g, "\n\n").trim();
        outBlob = new Blob([md], { type: "text/markdown" });
        outMime = "text/markdown";
        outName = "converted.md";
      }
    } else if (tool === "docx_to_txt" || tool === "docx_to_html") {
      const zip = unzipSync(new Uint8Array(await inputs[0].blob.arrayBuffer()));
      const xmlBytes = zip["word/document.xml"];
      if (!xmlBytes) throw new Error("Invalid DOCX file (missing word/document.xml).");
      const xmlText = new TextDecoder().decode(xmlBytes);
      const xmlDoc = new DOMParser().parseFromString(xmlText, "application/xml");
      const paras = Array.from(xmlDoc.getElementsByTagName("w:p")).map((p) =>
        Array.from(p.getElementsByTagName("w:t")).map((t) => t.textContent || "").join("")
      );
      if (tool === "docx_to_txt") {
        outBlob = new Blob([paras.join("\n")], { type: "text/plain;charset=utf-8" });
        outMime = "text/plain";
        outName = "document.txt";
      } else {
        const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        const html = paras.map((p) => `<p>${esc(p)}</p>`).join("\n");
        outBlob = new Blob([`<!doctype html><html><body>${html}</body></html>`], { type: "text/html" });
        outMime = "text/html";
        outName = "document.html";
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

    const resId = saveBlob(outBlob, outName, outMime, true);
    job.status = "done";
    job.progress = 100;
    job.message = "Done";
    job.result_file_id = resId;
    job.result_name = outName;
    job.result_size = outBlob.size;
    job.result_mime = outMime;
    job.result_meta = meta;
    syncRecentLocalStorage();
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
