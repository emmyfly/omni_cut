import { Project, TimelineData, Asset } from "../types/timeline";
import { getToken, setSession, clearSession } from "./auth";
import {
  AIVideoGeneration,
  AIVideoQuota,
  AIVideoJobList,
  TextToVideoPayload,
  ImageToVideoPayload,
  AIVideoCancelResponse
} from "../types/ai_video";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

// ── Authentication ──────────────────────────────────────────────────────────

const AUTH_PATHS = ["/auth/login", "/auth/register"];
let handlingUnauthorized = false;

function requestPath(input: RequestInfo | URL): string {
  if (typeof input === "string") return input;
  if (input instanceof URL) return input.toString();
  return (input as Request).url;
}

function redirectToLogin(): void {
  if (typeof window === "undefined") return;
  if (window.location.pathname.startsWith("/login")) return;
  const next = window.location.pathname + window.location.search;
  window.location.assign(`/login?next=${encodeURIComponent(next)}`);
}

/**
 * fetch() for the OmniCut API: attaches the login token and, when the API answers 401
 * (no session or an expired one), clears the session and sends the user to /login.
 */
export async function apiFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  const token = getToken();
  if (token && !headers.has("Authorization")) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(input, { ...init, headers });

  const isAuthCall = AUTH_PATHS.some((p) => requestPath(input).includes(p));
  if (res.status === 401 && !isAuthCall && !handlingUnauthorized && typeof window !== "undefined") {
    handlingUnauthorized = true;
    clearSession();
    redirectToLogin();
  }
  return res;
}

async function readError(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body?.detail === "string") return body.detail;
    if (Array.isArray(body?.detail) && body.detail[0]?.msg) return String(body.detail[0].msg);
  } catch {
    /* not JSON */
  }
  return fallback;
}

export async function loginUser(email: string, password: string): Promise<void> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) throw new Error(await readError(res, "Incorrect email or password"));
  const data = await res.json();
  handlingUnauthorized = false;
  setSession(data.access_token, data.email || email);
}

export async function registerUser(email: string, password: string, fullName?: string): Promise<void> {
  const res = await fetch(`${API_BASE}/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password, full_name: fullName || null }),
  });
  if (!res.ok) throw new Error(await readError(res, "Could not create the account"));
  await loginUser(email, password);
}

export function logoutUser(): void {
  clearSession();
  clearMediaToken();
}

// ── Media tokens (for <video>/<img> URLs that cannot send an Authorization header) ──

let mediaToken: string | null = null;
let mediaTokenRefreshTimer: ReturnType<typeof setInterval> | null = null;
const mediaTokenListeners = new Set<() => void>();

export function subscribeMediaToken(fn: () => void): () => void {
  mediaTokenListeners.add(fn);
  return () => {
    mediaTokenListeners.delete(fn);
  };
}

export function getMediaToken(): string | null {
  return mediaToken;
}

function clearMediaToken(): void {
  mediaToken = null;
  if (mediaTokenRefreshTimer) clearInterval(mediaTokenRefreshTimer);
  mediaTokenRefreshTimer = null;
  mediaTokenListeners.forEach((fn) => fn());
}

/** Fetches a short-lived media token and keeps it fresh (it expires after 15 minutes). */
export async function startMediaTokenRefresh(): Promise<void> {
  if (typeof window === "undefined" || !getToken()) return;
  const refresh = async () => {
    try {
      const res = await apiFetch(`${API_BASE}/auth/media-token`, { method: "POST" });
      if (!res.ok) return;
      mediaToken = (await res.json()).access_token ?? null;
      mediaTokenListeners.forEach((fn) => fn());
    } catch {
      /* transient: media URLs fall back to presigned links or retry on the next tick */
    }
  };
  if (!mediaTokenRefreshTimer) mediaTokenRefreshTimer = setInterval(refresh, 10 * 60 * 1000);
  await refresh();
}

/**
 * Appends the media token to URLs served by the API itself (e.g. /assets/{id}/preview).
 * Presigned object-storage links and other hosts are returned unchanged.
 */
export function withMediaToken(url: string | null | undefined): string {
  if (!url) return "";
  if (!mediaToken) return url;
  const apiRoot = API_BASE.replace(/\/api\/v1\/?$/, "");
  const isApiUrl = url.startsWith("/api/") || url.startsWith(`${apiRoot}/api/`);
  if (!isApiUrl || url.includes("access_token=")) return url;
  return `${url}${url.includes("?") ? "&" : "?"}access_token=${encodeURIComponent(mediaToken)}`;
}

export function getAssetMediaUrl(asset: { id: string; proxy_url?: string | null; thumbnail_url?: string | null }): string {
  if (asset.proxy_url) {
    if (asset.proxy_url.startsWith("http://") || asset.proxy_url.startsWith("https://")) {
      return withMediaToken(asset.proxy_url);
    }
    const root = API_BASE.replace(/\/api\/v1\/?$/, "");
    return withMediaToken(`${root}${asset.proxy_url.startsWith("/") ? "" : "/"}${asset.proxy_url}`);
  }
  return withMediaToken(`${API_BASE}/assets/${asset.id}/preview`);
}

export function isImageAsset(asset?: { mime_type?: string | null; file_name?: string | null } | null): boolean {
  if (!asset) return false;
  if (asset.mime_type && asset.mime_type.toLowerCase().startsWith("image/")) return true;
  if (asset.file_name && /\.(jpg|jpeg|png|webp|gif|svg)$/i.test(asset.file_name)) return true;
  return false;
}

export async function fetchProjects(): Promise<Project[]> {
  const res = await apiFetch(`${API_BASE}/projects`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch projects");
  return res.json();
}

export async function createProject(payload: {
  title: string;
  description?: string;
  aspect_ratio: string;
}): Promise<Project> {
  const res = await apiFetch(`${API_BASE}/projects`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to create project");
  return res.json();
}

export async function fetchProject(id: string): Promise<Project> {
  const res = await apiFetch(`${API_BASE}/projects/${id}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch project");
  return res.json();
}

export async function fetchTimeline(projectId: string): Promise<{
  id: string;
  version: number;
  tracks_data: TimelineData;
  duration_seconds: number;
}> {
  const res = await apiFetch(`${API_BASE}/timelines/by-project/${projectId}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch timeline");
  return res.json();
}

export async function saveTimeline(
  projectId: string,
  tracks_data: TimelineData,
  change_summary: string = "User update"
): Promise<any> {
  const res = await apiFetch(`${API_BASE}/timelines/by-project/${projectId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tracks_data, change_summary }),
  });
  if (!res.ok) throw new Error("Failed to save timeline");
  return res.json();
}

export async function fetchProjectAssets(projectId: string): Promise<Asset[]> {
  const res = await apiFetch(`${API_BASE}/assets/by-project/${projectId}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch assets");
  return res.json();
}

export async function initAssetUpload(payload: {
  project_id: string;
  file_name: string;
  file_size_bytes: number;
  mime_type: string;
}): Promise<{
  asset_id: string;
  upload_url: string;
  method: string;
  storage_key: string;
}> {
  const res = await apiFetch(`${API_BASE}/assets/init-upload`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to initialize asset upload");
  return res.json();
}

export async function completeAssetUpload(assetId: string): Promise<Asset> {
  const res = await apiFetch(`${API_BASE}/assets/${assetId}/complete-upload`, {
    method: "POST",
  });
  if (!res.ok) throw new Error("Failed to complete asset upload");
  return res.json();
}

export async function uploadFileDirect(key: string, file: File): Promise<void> {
  const formData = new FormData();
  formData.append("file", file);
  const res = await apiFetch(`${API_BASE}/assets/upload-direct?key=${encodeURIComponent(key)}`, {
    method: "POST",
    body: formData,
  });
  if (!res.ok) throw new Error("Direct file upload failed");
}

export async function fetchMediaLibrary(search?: string): Promise<Asset[]> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const query = search ? `?search=${encodeURIComponent(search)}` : "";
  const res = await apiFetch(`${API_BASE}/assets/library${query}`, { headers });
  if (!res.ok) throw new Error("Failed to load media library");
  return res.json();
}

export async function deleteAsset(assetId: string): Promise<{ asset_id: string; status: string; message: string }> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/assets/${assetId}`, {
    method: "DELETE",
    headers,
  });
  if (!res.ok) throw new Error("Failed to delete media asset");
  return res.json();
}

/**
 * When ingestion is handled by a background worker the upload response is still
 * "processing"/"pending". Polls the asset until it is ready or failed. Resolves with the
 * last known asset on timeout so callers never hang forever.
 */
export async function waitForAssetProcessing(
  asset: Asset,
  { intervalMs = 1500, timeoutMs = 10 * 60 * 1000 }: { intervalMs?: number; timeoutMs?: number } = {}
): Promise<Asset> {
  const isDone = (a?: { status?: string }) => !a?.status || a.status === "ready" || a.status === "failed";
  if (!asset?.id || isDone(asset)) return asset;

  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  let latest = asset;
  const deadline = Date.now() + timeoutMs;
  let consecutiveErrors = 0;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, intervalMs));
    try {
      const res = await apiFetch(`${API_BASE}/assets/${asset.id}`, { headers, cache: "no-store" });
      if (!res.ok) throw new Error(`status ${res.status}`);
      latest = await res.json();
      consecutiveErrors = 0;
      if (isDone(latest)) return latest;
    } catch {
      if (++consecutiveErrors >= 5) return latest;
    }
  }
  return latest;
}

export async function uploadAssetDirectStream(
  assetId: string,
  file: File,
  onProgress?: (percent: number) => void
): Promise<Asset> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/assets/upload-direct/${assetId}`);
    
    const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);

    if (xhr.upload && onProgress) {
      xhr.upload.onprogress = (evt) => {
        if (evt.lengthComputable) {
          const percent = Math.round((evt.loaded / evt.total) * 100);
          onProgress(percent);
        }
      };
    }

    xhr.onload = () => {
      if (xhr.status === 401 && typeof window !== "undefined") {
        clearSession();
        redirectToLogin();
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        let asset: Asset;
        try {
          asset = JSON.parse(xhr.responseText);
        } catch {
          resolve({} as any);
          return;
        }
        // The API may queue ingestion for a background worker; wait for the finished asset.
        waitForAssetProcessing(asset).then(resolve, () => resolve(asset));
      } else {
        try {
          const err = JSON.parse(xhr.responseText);
          reject(new Error(err.detail || `Upload failed with status ${xhr.status}`));
        } catch {
          reject(new Error(`Upload failed with status ${xhr.status}`));
        }
      }
    };

    xhr.onerror = () => reject(new Error("Network error during video upload"));

    const formData = new FormData();
    formData.append("file", file);
    xhr.send(formData);
  });
}

export async function uploadAssetInChunks(
  assetId: string,
  file: File,
  chunkSize: number = 2 * 1024 * 1024, // 2MB chunk default
  onProgress?: (percent: number) => void
): Promise<any> {
  const totalChunks = Math.ceil(file.size / chunkSize);
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;

  for (let idx = 0; idx < totalChunks; idx++) {
    const start = idx * chunkSize;
    const end = Math.min(file.size, start + chunkSize);
    const chunkBlob = file.slice(start, end);

    const formData = new FormData();
    formData.append("chunk_index", idx.toString());
    formData.append("total_chunks", totalChunks.toString());
    formData.append("file", chunkBlob, file.name);

    const headers: Record<string, string> = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;

    const res = await apiFetch(`${API_BASE}/assets/upload-chunk/${assetId}`, {
      method: "POST",
      headers,
      body: formData,
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `Chunk ${idx + 1}/${totalChunks} upload failed`);
    }

    if (onProgress) {
      const progress = Math.round(((idx + 1) / totalChunks) * 100);
      onProgress(progress);
    }
  }
}

export async function removeSilence(payload: {
  project_id: string;
  asset_id: string;
  noise_threshold_db?: number;
  min_silence_duration?: number;
}): Promise<{
  timeline: { id: string; version: number; tracks_data: TimelineData; duration_seconds: number };
  cuts_count: number;
  saved_seconds: number;
  new_duration: number;
}> {
  const res = await apiFetch(`${API_BASE}/edits/remove-silence`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_id: payload.project_id,
      asset_id: payload.asset_id,
      noise_threshold_db: payload.noise_threshold_db ?? -30.0,
      min_silence_duration: payload.min_silence_duration ?? 0.7,
    }),
  });
  if (!res.ok) throw new Error("Failed to remove silence");
  return res.json();
}

export async function generateCaptions(payload: {
  project_id: string;
  asset_id: string;
  sample_text?: string;
}): Promise<{ id: string; version: number; tracks_data: TimelineData; duration_seconds: number }> {
  const res = await apiFetch(`${API_BASE}/edits/generate-captions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to generate captions");
  return res.json();
}

export async function renderExport(payload: {
  project_id: string;
  preset?: string;
  crf?: number;
  audio_bitrate?: string;
  enable_denoise?: boolean;
}): Promise<{
  export_id: string;
  download_url: string;
  file_size_mb: number;
  duration_seconds: number;
  width: number;
  height: number;
}> {
  const res = await apiFetch(`${API_BASE}/edits/render-export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to render export");
  return res.json();
}

export interface SubmitRenderJobPayload {
  project_id: string;
  timeline_id?: string;
  preset?: string;
  crf?: number;
  audio_bitrate?: string;
  fps?: number;
  width?: number;
  height?: number;
  aspect_ratio?: string;
  enable_denoise?: boolean;
  /** Hard file-size limit; the API refuses sizes too small for the video (422 with the reason). */
  target_size_mb?: number;
}

export interface SubmitRenderJobResponse {
  job_id: string;
  export_id: string;
  project_id: string;
  status: string;
  message: string;
  notice?: string | null;
}

export interface RenderJobStatusResponse {
  id: string;
  project_id: string;
  task_type: string;
  status: string;
  progress_percentage: number;
  result_data: Record<string, any>;
  error_message?: string;
  created_at: string;
}

export interface ExportDetailsResponse {
  id: string;
  project_id: string;
  timeline_id: string;
  storage_key: string;
  width: number;
  height: number;
  duration_seconds: number;
  file_size_mb: number;
  status: string;
  error_message?: string;
  download_url?: string;
  created_at: string;
}

export async function submitRenderJob(payload: SubmitRenderJobPayload): Promise<SubmitRenderJobResponse> {
  const res = await apiFetch(`${API_BASE}/edits/render-jobs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to submit render job");
  }
  return res.json();
}

export async function getRenderJobStatus(jobId: string): Promise<RenderJobStatusResponse> {
  const res = await apiFetch(`${API_BASE}/edits/render-jobs/${jobId}`);
  if (!res.ok) throw new Error("Failed to fetch render job status");
  return res.json();
}

export async function cancelRenderJob(jobId: string): Promise<{ job_id: string; status: string; message: string }> {
  const res = await apiFetch(`${API_BASE}/edits/render-jobs/${jobId}/cancel`, {
    method: "POST"
  });
  if (!res.ok) throw new Error("Failed to cancel render job");
  return res.json();
}

export async function getExportDetails(exportId: string): Promise<ExportDetailsResponse> {
  const res = await apiFetch(`${API_BASE}/edits/exports/${exportId}`);
  if (!res.ok) throw new Error("Failed to fetch export details");
  return res.json();
}

export async function reduceNoise(payload: {
  project_id: string;
  asset_id: string;
  noise_reduction_db?: number;
  noise_floor_db?: number;
}): Promise<{
  asset_id: string;
  processed_storage_key: string;
  message: string;
}> {
  const res = await apiFetch(`${API_BASE}/edits/reduce-noise`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to reduce noise");
  return res.json();
}

export async function applyFormatPreset(payload: {
  project_id: string;
  preset: string;
}): Promise<{
  timeline: {
    id: string;
    project_id: string;
    version: number;
    duration_seconds: number;
    tracks_data: TimelineData;
    change_summary: string;
    created_at: string;
  };
  preset_name: string;
  dimensions: string;
  aspect_ratio: string;
}> {
  const res = await apiFetch(`${API_BASE}/edits/apply-format-preset`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to apply format preset");
  return res.json();
}

export interface EditPlanAction {
  action_type: string;
  description: string;
  parameters: Record<string, any>;
}

export interface EditPlanResponse {
  id: string;
  project_id: string;
  user_prompt: string;
  summary: string;
  status: string;
  actions: EditPlanAction[];
  estimated_duration_delta: number;
  affected_tracks: string[];
  needs_clarification?: boolean;
  clarification_question?: string;
  parent_plan_id?: string;
  validation_warnings?: string[];
  created_at: string;
}

export interface ApplyPlanResponse {
  plan_id: string;
  status: string;
  message: string;
  timeline: {
    id: string;
    project_id: string;
    version: number;
    duration_seconds: number;
    tracks_data: TimelineData;
    change_summary: string;
    created_at: string;
  };
  applied_actions_count: number;
}

export async function generateEditPlan(
  projectId: string, 
  userPrompt: string, 
  parentPlanId?: string
): Promise<EditPlanResponse> {
  const res = await apiFetch(`${API_BASE}/edits/generate-plan`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ 
      project_id: projectId, 
      user_prompt: userPrompt,
      parent_plan_id: parentPlanId
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to generate edit plan");
  }
  return res.json();
}

export async function applyEditPlan(planId: string): Promise<ApplyPlanResponse> {
  const res = await apiFetch(`${API_BASE}/edits/plans/${planId}/apply`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to apply edit plan");
  }
  return res.json();
}

export async function rejectEditPlan(planId: string): Promise<{ status: string; plan_id: string }> {
  const res = await apiFetch(`${API_BASE}/edits/plans/${planId}/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to reject edit plan");
  }
  return res.json();
}

export interface PricingPlan {
  tier_id: string;
  name: string;
  price_ngn: number;
  price_usd: number;
  billing_cycle: string;
  features: string[];
}

export interface InitializePaymentResponse {
  checkout_url: string;
  reference: string;
  provider: string;
  amount: number;
  currency: string;
}

export interface VerifyPaymentResponse {
  reference: string;
  status: string;
  plan_tier: string;
  user_tier: string;
  message: string;
}

export async function fetchPricingPlans(): Promise<PricingPlan[]> {
  const res = await apiFetch(`${API_BASE}/payments/plans`);
  if (!res.ok) throw new Error("Failed to load pricing plans");
  return res.json();
}

export async function initializePayment(payload: {
  plan_tier: string;
  currency: string;
  provider: string;
}): Promise<InitializePaymentResponse> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/payments/initialize`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Payment initialization failed");
  }
  return res.json();
}

export async function verifyPayment(reference: string): Promise<VerifyPaymentResponse> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/payments/verify/${reference}`, { headers });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Payment verification failed");
  }
  return res.json();
}

export async function fetchUserTransactions(): Promise<any[]> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/payments/transactions`, { headers });
  if (!res.ok) throw new Error("Failed to fetch transactions");
  return res.json();
}

export async function apiTrimClip(projectId: string, payload: {
  clip_id: string;
  source_in: number;
  source_out: number;
  timeline_in?: number;
  timeline_out?: number;
}): Promise<any> {
  const res = await apiFetch(`${API_BASE}/timelines/by-project/${projectId}/trim`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to trim clip");
  }
  return res.json();
}

export async function apiToggleMute(projectId: string, payload: {
  track_id?: string;
  clip_id?: string;
  muted?: boolean;
  volume?: number;
}): Promise<any> {
  const res = await apiFetch(`${API_BASE}/timelines/by-project/${projectId}/mute`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update audio mute/volume");
  }
  return res.json();
}

export async function apiUpdateCanvas(projectId: string, payload: {
  aspect_ratio: string;
  width?: number;
  height?: number;
}): Promise<any> {
  const res = await apiFetch(`${API_BASE}/timelines/by-project/${projectId}/canvas`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update canvas aspect ratio");
  }
  return res.json();
}

// ── Advanced AI Content Understanding & Subtitle Intelligence (Phase 10) ──

export async function triggerAssetAnalysis(assetId: string, forceReanalyze: boolean = false): Promise<any> {
  const res = await apiFetch(`${API_BASE}/assets/${assetId}/analyze?force_reanalyze=${forceReanalyze}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to initiate asset analysis");
  }
  return res.json();
}

export async function getAssetAnalysis(assetId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/assets/${assetId}/analysis`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to retrieve asset analysis");
  }
  return res.json();
}

export async function getProjectRecommendations(projectId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/projects/${projectId}/recommendations`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to fetch editing recommendations");
  }
  return res.json();
}

export async function updateCaptionCue(
  timelineId: string,
  cueId: string,
  payload: { text?: string; start?: number; end?: number; speaker_name?: string }
): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/cues/${cueId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update caption cue");
  }
  return res.json();
}

export function getCaptionExportUrl(timelineId: string, format: "srt" | "vtt" = "srt"): string {
  return `${API_BASE}/edits/captions/${timelineId}/export?format=${format}`;
}

// ── Phase 11: Caption & Subtitle Management SDK ──

export async function addCaptionCue(
  timelineId: string,
  payload: { start: number; end: number; text: string; speaker_id?: string; speaker_name?: string; track_id?: string }
): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/cues`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to add caption cue");
  }
  return res.json();
}

export async function splitCaptionCue(timelineId: string, cueId: string, splitTime: number): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/cues/${cueId}/split`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ split_time: splitTime }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to split caption cue");
  }
  return res.json();
}

export async function mergeCaptionCues(timelineId: string, cueId1: string, cueId2: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/cues/merge`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cue_id_1: cueId1, cue_id_2: cueId2 }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to merge caption cues");
  }
  return res.json();
}

export async function deleteCaptionCue(timelineId: string, cueId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/cues/${cueId}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to delete caption cue");
  }
  return res.json();
}

export async function updateCaptionStyle(timelineId: string, payload: any, trackId?: string): Promise<any> {
  const url = trackId
    ? `${API_BASE}/edits/captions/${timelineId}/style?track_id=${trackId}`
    : `${API_BASE}/edits/captions/${timelineId}/style`;
  const res = await apiFetch(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update caption style");
  }
  return res.json();
}

export async function importSubtitles(
  timelineId: string,
  payload: { content: string; format: "srt" | "vtt"; language?: string }
): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to import subtitle file");
  }
  return res.json();
}

export async function translateSubtitles(
  timelineId: string,
  payload: { target_language: string; source_track_id?: string }
): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/translate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to translate subtitles");
  }
  return res.json();
}

export async function checkCaptionQuality(timelineId: string, trackId?: string, requireSpeakers?: boolean): Promise<any> {
  const params = new URLSearchParams();
  if (trackId) params.append("track_id", trackId);
  if (requireSpeakers) params.append("require_speakers", "true");
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/quality-check?${params.toString()}`);
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to check caption quality");
  }
  return res.json();
}

export async function updateSpeakerLabels(timelineId: string, speakerId: string, speakerName: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/edits/captions/${timelineId}/speakers`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ speaker_id: speakerId, speaker_name: speakerName }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to update speaker label");
  }
  return res.json();
}

// ── Phase 12: Templates, Branding, Presets, Localization & Usage ────────────

export async function fetchTemplates(category?: string, aspectRatio?: string): Promise<any[]> {
  const params = new URLSearchParams();
  if (category) params.append("category", category);
  if (aspectRatio) params.append("aspect_ratio", aspectRatio);
  const res = await apiFetch(`${API_BASE}/templates?${params.toString()}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch templates");
  return res.json();
}

export async function fetchTemplate(templateId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/templates/${templateId}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch template");
  return res.json();
}

export async function createCustomTemplate(payload: any): Promise<any> {
  const res = await apiFetch(`${API_BASE}/templates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to save template");
  }
  return res.json();
}

export async function instantiateTemplate(templateId: string, payload: {
  project_title: string;
  media_replacements: Record<string, string>;
  text_replacements?: Record<string, string>;
  brand_profile_id?: string;
  aspect_ratio?: string;
}): Promise<any> {
  const res = await apiFetch(`${API_BASE}/templates/${templateId}/instantiate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to instantiate template");
  }
  return res.json();
}

export async function deleteCustomTemplate(templateId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/templates/${templateId}`, { method: "DELETE" });
  if (!res.ok) throw new Error("Failed to delete template");
  return res.json();
}

export async function fetchBrandProfiles(): Promise<any[]> {
  const res = await apiFetch(`${API_BASE}/branding`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch brand profiles");
  return res.json();
}

export async function createBrandProfile(payload: {
  brand_name: string;
  logo_asset_id?: string;
  primary_color: string;
  secondary_color: string;
  accent_color: string;
  font_family: string;
  intro_asset_id?: string;
  outro_asset_id?: string;
}): Promise<any> {
  const res = await apiFetch(`${API_BASE}/branding`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Failed to create brand profile");
  }
  return res.json();
}

export async function updateBrandProfile(profileId: string, payload: any): Promise<any> {
  const res = await apiFetch(`${API_BASE}/branding/${profileId}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to update brand profile");
  return res.json();
}

export async function deleteBrandProfile(profileId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/branding/${profileId}`, { method: "DELETE" });
  if (!res.ok) throw new Error("Failed to delete brand profile");
  return res.json();
}

export async function applyBrandToProject(profileId: string, projectId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/branding/${profileId}/apply-to-project/${projectId}`, {
    method: "POST"
  });
  if (!res.ok) throw new Error("Failed to apply brand profile");
  return res.json();
}

export async function fetchExportPresets(): Promise<any[]> {
  const res = await apiFetch(`${API_BASE}/edits/export-presets`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch export presets");
  return res.json();
}

export async function estimateOperationCost(payload: {
  operation_type: string;
  duration_seconds?: number;
  file_size_bytes?: number;
  resolution?: string;
}): Promise<any> {
  const res = await apiFetch(`${API_BASE}/usage/estimate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to estimate operation cost");
  return res.json();
}

export async function fetchUsageSummary(): Promise<any> {
  const res = await apiFetch(`${API_BASE}/usage/summary`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch usage summary");
  return res.json();
}

export async function fetchSupportedLocales(): Promise<any[]> {
  const res = await apiFetch(`${API_BASE}/localization/locales`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch locales");
  return res.json();
}

export async function fetchLocaleTranslations(locale: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/localization/translations/${locale}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch translations");
  return res.json();
}

export async function getAssetUploadStatus(assetId: string): Promise<any> {
  const res = await apiFetch(`${API_BASE}/assets/${assetId}/upload-status`, { cache: "no-store" });
  if (!res.ok) throw new Error("Failed to fetch asset upload status");
  return res.json();
}

// ── AI Video Studio API Methods ─────────────────────────────────────────────

export async function submitTextToVideo(payload: TextToVideoPayload): Promise<AIVideoGeneration> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/ai-video/generate`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const message = err.detail || `Video generation failed with status ${res.status}`;
    const errorObj = new Error(message) as Error & { status?: number };
    errorObj.status = res.status;
    throw errorObj;
  }
  return res.json();
}

export async function submitImageToVideo(payload: ImageToVideoPayload): Promise<AIVideoGeneration> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/ai-video/generate-from-image`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const message = err.detail || `Image-to-video generation failed with status ${res.status}`;
    const errorObj = new Error(message) as Error & { status?: number };
    errorObj.status = res.status;
    throw errorObj;
  }
  return res.json();
}

export async function getAIVideoJob(generationId: string): Promise<AIVideoGeneration> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/ai-video/jobs/${generationId}`, {
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const message = err.detail || `Failed to fetch generation job ${generationId}`;
    const errorObj = new Error(message) as Error & { status?: number };
    errorObj.status = res.status;
    throw errorObj;
  }
  return res.json();
}

export async function listAIVideoJobs(params?: {
  limit?: number;
  offset?: number;
  status?: string;
}): Promise<AIVideoJobList> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const queryParams = new URLSearchParams();
  if (params?.limit !== undefined) queryParams.set("limit", params.limit.toString());
  if (params?.offset !== undefined) queryParams.set("offset", params.offset.toString());
  if (params?.status) queryParams.set("status", params.status);

  const url = `${API_BASE}/ai-video/jobs${queryParams.toString() ? `?${queryParams.toString()}` : ""}`;
  const res = await apiFetch(url, { headers, cache: "no-store" });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const message = err.detail || "Failed to list AI video generation jobs";
    const errorObj = new Error(message) as Error & { status?: number };
    errorObj.status = res.status;
    throw errorObj;
  }
  return res.json();
}

export async function cancelAIVideoJob(generationId: string): Promise<AIVideoCancelResponse> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/ai-video/jobs/${generationId}/cancel`, {
    method: "POST",
    headers,
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const message = err.detail || `Failed to cancel generation job ${generationId}`;
    const errorObj = new Error(message) as Error & { status?: number };
    errorObj.status = res.status;
    throw errorObj;
  }
  return res.json();
}

export async function getAIVideoQuota(): Promise<AIVideoQuota> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/ai-video/quota`, {
    headers,
    cache: "no-store",
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const message = err.detail || "Failed to fetch AI video quota";
    const errorObj = new Error(message) as Error & { status?: number };
    errorObj.status = res.status;
    throw errorObj;
  }
  return res.json();
}

export async function saveAIVideoToLibrary(generationId: string): Promise<Asset> {
  const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
  const headers: Record<string, string> = {};
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await apiFetch(`${API_BASE}/ai-video/jobs/${generationId}/save-to-library`, {
    method: "POST",
    headers,
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    const message = err.detail || "Failed to save AI video to media library";
    const errorObj = new Error(message) as Error & { status?: number };
    errorObj.status = res.status;
    throw errorObj;
  }
  return res.json();
}






