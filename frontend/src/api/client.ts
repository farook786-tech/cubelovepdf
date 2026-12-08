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
  const res = await fetch("/api/session", { credentials: "same-origin" });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function uploadFile(file: File): Promise<UploadedFile> {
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
  const res = await fetch(`/api/jobs/${jobId}/cancel`, {
    method: "POST",
    credentials: "same-origin",
    headers: { "X-CSRF-Token": getCookie("clpdf_csrf") },
  });
  if (!res.ok) throw new Error(await parseError(res));
}

export async function getRecentJobs(): Promise<JobRecord[]> {
  const res = await fetch("/api/jobs/recent", { credentials: "same-origin" });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function deleteJob(jobId: string): Promise<void> {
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
  return `/api/files/${fileId}/download`;
}

export function previewUrl(fileId: string): string {
  return `/api/files/${fileId}/preview`;
}
