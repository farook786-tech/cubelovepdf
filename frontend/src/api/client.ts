import {
  getStaticBlobUrl,
  runStaticJob,
  staticCancelJob,
  staticDeleteJob,
  staticGetRecentJobs,
  staticUploadFile,
} from "../static/browserEngine";

export const IS_STATIC_MODE = import.meta.env.VITE_STATIC_MODE === "true";

export interface SessionInfo {
  max_file_size_mb: number;
  retention_days: number;
}

export interface UploadedFile {
  id: string;
  display_name: string;
  mime_type: string;
  size_bytes: number;
  storage_kind: string;
  created_at: string;
  expires_at: string;
}

export interface JobRecord {
  id: string;
  tool: string;
  status: "queued" | "processing" | "done" | "failed" | "cancelled";
  progress: number;
  message: string;
  input_file_ids: string[];
  result_file_id: string | null;
  result_meta: Record<string, unknown>;
  created_at: string;
  expires_at: string;
  result_name?: string | null;
  result_size?: number | null;
  result_mime?: string | null;
}

const staticListeners = new Map<string, (ev: Partial<JobRecord>) => void>();

function getCookie(name: string): string {
  const match = document.cookie.match(new RegExp(`(^| )${name}=([^;]+)`));
  return match ? decodeURIComponent(match[2]) : "";
}

async function parseError(res: Response): Promise<string> {
  try {
    const data = await res.json();
    return data.detail || data.message || `Request failed (${res.status})`;
  } catch {
    return `Request failed (${res.status})`;
  }
}

export async function initSession(): Promise<SessionInfo> {
  if (IS_STATIC_MODE) {
    return { max_file_size_mb: 100, retention_days: 0 };
  }
  const res = await fetch("/api/session", { credentials: "same-origin" });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function uploadFile(file: File): Promise<UploadedFile> {
  if (IS_STATIC_MODE) {
    return staticUploadFile(file);
  }
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/files/upload", {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-CSRF-Token": getCookie("clpdf_csrf") },
    body: form,
  });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function createJob(
  tool: string,
  inputFileIds: string[],
  options: Record<string, unknown> = {}
): Promise<JobRecord> {
  if (IS_STATIC_MODE) {
    const initial: JobRecord = {
      id: "pending",
      tool,
      status: "processing",
      progress: 5,
      message: "Starting...",
      input_file_ids: inputFileIds,
      result_file_id: null,
      result_meta: {},
      created_at: new Date().toISOString(),
      expires_at: new Date().toISOString(),
    };
    const promise = runStaticJob(tool, inputFileIds, options, (ev) => {
      staticListeners.get(initial.id)?.(ev);
    });
    promise.then((doneJob) => {
      staticListeners.get(initial.id)?.(doneJob);
    });
    return initial;
  }
  const res = await fetch("/api/jobs", {
    method: "POST",
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": getCookie("clpdf_csrf"),
    },
    body: JSON.stringify({ tool, input_file_ids: inputFileIds, options }),
  });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function cancelJob(jobId: string): Promise<void> {
  if (IS_STATIC_MODE) {
    staticCancelJob(jobId);
    return;
  }
  const res = await fetch(`/api/jobs/${jobId}/cancel`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-CSRF-Token": getCookie("clpdf_csrf") },
  });
  if (!res.ok) throw new Error(await parseError(res));
}

export async function getRecentJobs(): Promise<JobRecord[]> {
  if (IS_STATIC_MODE) {
    return staticGetRecentJobs();
  }
  const res = await fetch("/api/jobs/recent", { credentials: "same-origin" });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function deleteJob(jobId: string): Promise<void> {
  if (IS_STATIC_MODE) {
    staticDeleteJob(jobId);
    return;
  }
  const res = await fetch(`/api/jobs/${jobId}`, {
    method: "DELETE",
    credentials: "same-origin",
    headers: { "X-CSRF-Token": getCookie("clpdf_csrf") },
  });
  if (!res.ok) throw new Error(await parseError(res));
}

export function subscribeJobEvents(
  jobId: string,
  onEvent: (job: Partial<JobRecord>) => void,
  onError: () => void
): () => void {
  if (IS_STATIC_MODE) {
    staticListeners.set(jobId, onEvent);
    return () => {
      staticListeners.delete(jobId);
    };
  }
  const es = new EventSource(`/api/jobs/${jobId}/events`, { withCredentials: true });
  es.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data) as Partial<JobRecord>;
      onEvent(data);
      if (data.status === "done" || data.status === "failed" || data.status === "cancelled") {
        es.close();
      }
    } catch {
      onError();
    }
  };
  es.onerror = () => {
    es.close();
    onError();
  };
  return () => es.close();
}

export function downloadUrl(fileId: string): string {
  if (IS_STATIC_MODE) return getStaticBlobUrl(fileId);
  return `/api/files/${fileId}/download`;
}

export function previewUrl(fileId: string): string {
  if (IS_STATIC_MODE) return getStaticBlobUrl(fileId);
  return `/api/files/${fileId}/preview`;
}

export interface TextBlock {
  id: string;
  page: number;
  text: string;
  x: number;
  y: number;
  width: number;
  height: number;
  fontname: string;
  size: number;
  color: string;
  bold: boolean;
  italic: boolean;
  editable: boolean;
  is_scanned_ocr?: boolean;
  reason: string;
}

export interface PdfPageTextInfo {
  page: number;
  width: number;
  height: number;
  is_scanned: boolean;
  blocks: TextBlock[];
}

export interface PdfTextInspection {
  total_pages: number;
  has_signature: boolean;
  has_forms: boolean;
  ocr_available?: boolean;
  pages: PdfPageTextInfo[];
}

export async function fetchPdfTextBlocks(fileId: string): Promise<PdfTextInspection> {
  const res = await fetch(`/api/files/${fileId}/text-blocks`, { credentials: "same-origin" });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}
