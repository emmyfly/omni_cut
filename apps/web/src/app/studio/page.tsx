"use client";

import { useMediaToken } from "../../lib/useMediaToken";
import React, { useEffect, useState, useRef, useCallback } from "react";
import Link from "next/link";
import {
  Sparkles,
  ArrowLeft,
  Video,
  Image as ImageIcon,
  Clock,
  Layers,
  CheckCircle2,
  AlertCircle,
  XCircle,
  RefreshCw,
  FolderOpen,
  Crown,
  Play,
  Sliders,
  Send,
  Trash2,
  ExternalLink,
  ChevronRight,
  ShieldAlert,
  Film,
  Download,
  Info
} from "lucide-react";

import {
  AIVideoGeneration,
  AIVideoQuota,
  AIVideoStatus,
  AIAspectRatio,
  AIResolution,
} from "../../types/ai_video";
import { Asset, Project } from "../../types/timeline";
import {
  submitTextToVideo,
  submitImageToVideo,
  getAIVideoJob,
  listAIVideoJobs,
  cancelAIVideoJob,
  getAIVideoQuota,
  saveAIVideoToLibrary,
  fetchProjects,
  fetchMediaLibrary,
  initAssetUpload,
  uploadAssetDirectStream,
  withMediaToken
} from "../../lib/api";

function generateUUID(): string {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function getStatusBadge(status: AIVideoStatus) {
  switch (status) {
    case "QUEUED":
      return { label: "Queued", color: "bg-amber-500/10 text-amber-400 border-amber-500/20" };
    case "SUBMITTED":
      return { label: "Submitted", color: "bg-blue-500/10 text-blue-400 border-blue-500/20" };
    case "PROCESSING":
      return { label: "Processing", color: "bg-indigo-500/10 text-indigo-400 border-indigo-500/20 animate-pulse" };
    case "DOWNLOADING":
      return { label: "Downloading", color: "bg-cyan-500/10 text-cyan-400 border-cyan-500/20" };
    case "VALIDATING":
      return { label: "Validating", color: "bg-purple-500/10 text-purple-400 border-purple-500/20" };
    case "COMPLETED":
      return { label: "Completed", color: "bg-emerald-500/10 text-emerald-400 border-emerald-500/20" };
    case "FAILED":
      return { label: "Failed", color: "bg-rose-500/10 text-rose-400 border-rose-500/20" };
    case "CANCELLED":
      return { label: "Cancelled", color: "bg-slate-500/10 text-slate-400 border-slate-500/20" };
    default:
      return { label: status, color: "bg-slate-800 text-slate-300 border-slate-700" };
  }
}

export default function AIStudioPage() {
  useMediaToken(); // keeps media URLs authenticated and re-renders when the token refreshes
  // Modes: text-to-video vs image-to-video
  const [mode, setMode] = useState<"text" | "image">("text");

  // Form states
  const [prompt, setPrompt] = useState("");
  const [negativePrompt, setNegativePrompt] = useState("");
  const [aspectRatio, setAspectRatio] = useState<AIAspectRatio>("16:9");
  const [duration, setDuration] = useState<number>(5.0);
  const [resolution, setResolution] = useState<AIResolution>("1080p");
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [selectedImageAssetId, setSelectedImageAssetId] = useState<string>("");
  const [selectedImagePreview, setSelectedImagePreview] = useState<string | null>(null);

  // Client idempotency token: initialized per composition
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() => generateUUID());

  // Data states
  const [quota, setQuota] = useState<AIVideoQuota | null>(null);
  const [activeJob, setActiveJob] = useState<AIVideoGeneration | null>(null);
  const [jobHistory, setJobHistory] = useState<AIVideoGeneration[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [libraryAssets, setLibraryAssets] = useState<Asset[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("ALL");

  // UI state
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isCancelling, setIsCancelling] = useState(false);
  const [isSavingAsset, setIsSavingAsset] = useState(false);
  const [savedAssetId, setSavedAssetId] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [showImageSelector, setShowImageSelector] = useState(false);
  const [isUploadingImage, setIsUploadingImage] = useState(false);

  const pollTimerRef = useRef<NodeJS.Timeout | null>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);

  // Load initial quota, projects, and library
  const loadInitialData = useCallback(async () => {
    try {
      const [quotaData, historyData, projectsData, mediaData] = await Promise.all([
        getAIVideoQuota().catch(() => null),
        listAIVideoJobs({ limit: 20 }).catch(() => ({ items: [], total: 0, limit: 20, offset: 0 })),
        fetchProjects().catch(() => []),
        fetchMediaLibrary().catch(() => []),
      ]);

      if (quotaData) setQuota(quotaData);
      setJobHistory(historyData.items || []);
      setProjects(projectsData || []);
      setLibraryAssets(mediaData || []);

      // If there is an active (non-terminal) job in history, focus on it
      const inFlight = historyData.items?.find((j: AIVideoGeneration) =>
        ["QUEUED", "SUBMITTED", "PROCESSING", "DOWNLOADING", "VALIDATING"].includes(j.status)
      );
      if (inFlight && !activeJob) {
        setActiveJob(inFlight);
      }
    } catch (err: any) {
      console.warn("Failed loading initial Studio data:", err);
    }
  }, [activeJob]);

  useEffect(() => {
    loadInitialData();
  }, [loadInitialData]);

  // Polling loop for active in-flight job
  useEffect(() => {
    if (!activeJob) {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
      return;
    }

    const terminalStates = ["COMPLETED", "FAILED", "CANCELLED"];
    if (terminalStates.includes(activeJob.status)) {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
      return;
    }

    // Active polling every 1.5s
    pollTimerRef.current = setInterval(async () => {
      try {
        const updated = await getAIVideoJob(activeJob.id);
        setActiveJob(updated);

        // Update in history list as well
        setJobHistory((prev) =>
          prev.map((item) => (item.id === updated.id ? updated : item))
        );

        // If job entered terminal state, refresh quota
        if (terminalStates.includes(updated.status)) {
          if (pollTimerRef.current) clearInterval(pollTimerRef.current);
          getAIVideoQuota().then(setQuota).catch(() => {});
        }
      } catch (err) {
        console.error("Job polling error:", err);
      }
    }, 1500);

    return () => {
      if (pollTimerRef.current) clearInterval(pollTimerRef.current);
    };
  }, [activeJob?.id, activeJob?.status]);

  // Handle Text-to-Video submit
  const handleTextSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || prompt.length < 3) {
      setErrorMessage("Please enter a creative video prompt (minimum 3 characters).");
      return;
    }

    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    setSavedAssetId(null);

    try {
      const response = await submitTextToVideo({
        prompt: prompt.trim(),
        negative_prompt: negativePrompt.trim() || undefined,
        aspect_ratio: aspectRatio,
        duration_seconds: duration,
        resolution: resolution,
        project_id: selectedProjectId || undefined,
        idempotency_key: idempotencyKey,
      });

      setActiveJob(response);
      setJobHistory((prev) => [response, ...prev.filter((j) => j.id !== response.id)]);
      setSuccessMessage("Generation job submitted successfully! Tracking progress below.");

      // Refresh quota reservation immediately
      getAIVideoQuota().then(setQuota).catch(() => {});

      // Cycle idempotency key for subsequent distinct requests
      setIdempotencyKey(generateUUID());
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to submit video generation request.");
    } finally {
      setIsSubmitting(false);
    }
  };

  // Handle Image-to-Video submit
  const handleImageSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedImageAssetId) {
      setErrorMessage("Please select or upload a source image for animation.");
      return;
    }
    if (!prompt.trim() || prompt.length < 3) {
      setErrorMessage("Please enter a motion prompt describing desired camera/subject movement.");
      return;
    }

    setIsSubmitting(true);
    setErrorMessage(null);
    setSuccessMessage(null);
    setSavedAssetId(null);

    try {
      const response = await submitImageToVideo({
        image_asset_id: selectedImageAssetId,
        prompt: prompt.trim(),
        negative_prompt: negativePrompt.trim() || undefined,
        aspect_ratio: aspectRatio,
        duration_seconds: duration,
        resolution: resolution,
        project_id: selectedProjectId || undefined,
        idempotency_key: idempotencyKey,
      });

      setActiveJob(response);
      setJobHistory((prev) => [response, ...prev.filter((j) => j.id !== response.id)]);
      setSuccessMessage("Image animation job submitted successfully! Tracking progress below.");

      getAIVideoQuota().then(setQuota).catch(() => {});
      setIdempotencyKey(generateUUID());
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to submit image animation request.");
    } finally {
      setIsSubmitting(false);
    }
  };

  // Handle job cancellation
  const handleCancelJob = async (jobId: string) => {
    if (!confirm("Are you sure you want to cancel this video generation? Remaining quota will be released.")) {
      return;
    }

    setIsCancelling(true);
    try {
      const cancelRes = await cancelAIVideoJob(jobId);
      if (activeJob && activeJob.id === jobId) {
        setActiveJob((prev) => (prev ? { ...prev, status: "CANCELLED" } : null));
      }
      setJobHistory((prev) =>
        prev.map((j) => (j.id === jobId ? { ...j, status: "CANCELLED" } : j))
      );
      setSuccessMessage(cancelRes.message || "Job cancelled successfully.");
      getAIVideoQuota().then(setQuota).catch(() => {});
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to cancel generation job.");
    } finally {
      setIsCancelling(false);
    }
  };

  // Handle save mock output to user media library
  const handleSaveToLibrary = async (jobId: string) => {
    setIsSavingAsset(true);
    setErrorMessage(null);
    try {
      const asset = await saveAIVideoToLibrary(jobId);
      setSavedAssetId(asset.id);
      setSuccessMessage("AI video saved to your Media Library!");
      // Refresh media library assets list
      fetchMediaLibrary().then(setLibraryAssets).catch(() => {});
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to save AI video to Media Library.");
    } finally {
      setIsSavingAsset(false);
    }
  };

  // Handle uploading a new image for image-to-video
  const handleImageUpload = async (file: File) => {
    if (!file || !file.type.startsWith("image/")) {
      setErrorMessage("Please select a valid image file (PNG, JPEG, WebP).");
      return;
    }

    setIsUploadingImage(true);
    setErrorMessage(null);
    try {
      const initRes = await initAssetUpload({
        project_id: selectedProjectId || "",
        file_name: file.name,
        file_size_bytes: file.size,
        mime_type: file.type,
      });

      await uploadAssetDirectStream(initRes.asset_id, file);
      setSelectedImageAssetId(initRes.asset_id);
      setSelectedImagePreview(URL.createObjectURL(file));
      setShowImageSelector(false);

      // Refresh library
      fetchMediaLibrary().then(setLibraryAssets).catch(() => {});
    } catch (err: any) {
      setErrorMessage(err.message || "Failed to upload image.");
    } finally {
      setIsUploadingImage(false);
      if (imageInputRef.current) imageInputRef.current.value = "";
    }
  };

  // Filter history
  const filteredHistory = statusFilter === "ALL"
    ? jobHistory
    : jobHistory.filter((j) => j.status === statusFilter);

  const isJobCancellable = activeJob && ["QUEUED", "SUBMITTED", "PROCESSING"].includes(activeJob.status);

  return (
    <div className="min-h-screen bg-[#090a0f] text-slate-100 flex flex-col selection:bg-indigo-600 selection:text-white">
      {/* Header */}
      <header className="border-b border-slate-800/80 bg-[#0d0f17]/80 backdrop-blur-md sticky top-0 z-40 px-6 py-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <Link
            href="/"
            className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
            title="Back to Dashboard"
          >
            <ArrowLeft className="h-4 w-4" />
          </Link>

          <div className="flex items-center gap-2.5">
            <div className="h-9 w-9 rounded-xl bg-gradient-to-tr from-indigo-600 via-purple-600 to-pink-500 p-0.5 flex items-center justify-center shadow-lg shadow-indigo-500/20">
              <div className="h-full w-full bg-[#0d0f17] rounded-[10px] flex items-center justify-center">
                <Sparkles className="h-4 w-4 text-indigo-400" />
              </div>
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="font-bold text-sm tracking-tight text-white">
                  OmniCut AI Video Studio
                </h1>
                <span className="text-[10px] font-semibold tracking-wider uppercase px-2 py-0.5 rounded-full bg-indigo-500/10 border border-indigo-500/20 text-indigo-300">
                  Mock Engine Active
                </span>
              </div>
              <p className="text-xs text-slate-400">
                Generate high-definition scenes from text prompts and still imagery
              </p>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-3">
          <Link
            href="/library"
            className="flex items-center gap-1.5 px-3 py-1.5 border border-slate-800 hover:border-indigo-500/40 bg-[#121522] text-slate-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
          >
            <FolderOpen className="h-3.5 w-3.5 text-indigo-400" />
            <span>Media Library</span>
          </Link>

          <Link
            href="/billing"
            className="flex items-center gap-1.5 px-3 py-1.5 border border-slate-800 hover:border-amber-500/40 bg-[#121522] text-slate-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
          >
            <Crown className="h-3.5 w-3.5 text-amber-400" />
            <span>Quota & Plans</span>
          </Link>
        </div>
      </header>

      {/* Main Container */}
      <main className="flex-1 max-w-7xl w-full mx-auto px-6 py-8 space-y-8">
        {/* Alerts */}
        {errorMessage && (
          <div className="flex items-start gap-3 p-4 rounded-xl bg-rose-950/40 border border-rose-500/30 text-rose-300 text-xs">
            <AlertCircle className="h-4 w-4 mt-0.5 shrink-0 text-rose-400" />
            <div className="flex-1">
              <p className="font-semibold">{errorMessage}</p>
              {errorMessage.toLowerCase().includes("quota exceeded") && (
                <Link href="/billing" className="underline mt-1 inline-block text-rose-200">
                  Upgrade your plan to get additional video generation quota &rarr;
                </Link>
              )}
            </div>
            <button onClick={() => setErrorMessage(null)} className="text-rose-400 hover:text-white">
              <XCircle className="h-4 w-4" />
            </button>
          </div>
        )}

        {successMessage && (
          <div className="flex items-start gap-3 p-4 rounded-xl bg-emerald-950/40 border border-emerald-500/30 text-emerald-300 text-xs">
            <CheckCircle2 className="h-4 w-4 mt-0.5 shrink-0 text-emerald-400" />
            <div className="flex-1">
              <p className="font-semibold">{successMessage}</p>
            </div>
            <button onClick={() => setSuccessMessage(null)} className="text-emerald-400 hover:text-white">
              <XCircle className="h-4 w-4" />
            </button>
          </div>
        )}

        {/* Quota Banner */}
        {quota && (
          <div className="p-5 rounded-2xl bg-[#0e111a] border border-slate-800/80 shadow-lg flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">
                  Generation Allowance
                </span>
                <span className="px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wide bg-amber-500/10 text-amber-400 border border-amber-500/20">
                  {quota.tier} Plan
                </span>
              </div>
              <div className="flex items-baseline gap-2">
                <span className="text-2xl font-bold text-white tracking-tight">
                  {quota.remaining_seconds.toFixed(1)}s
                </span>
                <span className="text-xs text-slate-400">
                  available of {quota.total_quota_seconds.toFixed(0)}s monthly quota
                </span>
              </div>
            </div>

            <div className="w-full md:w-80 space-y-2">
              <div className="flex justify-between text-xs text-slate-400">
                <span>Used: {quota.used_seconds.toFixed(1)}s</span>
                {quota.reserved_seconds > 0 && (
                  <span className="text-amber-400">Reserved: {quota.reserved_seconds.toFixed(1)}s</span>
                )}
                <span>Active Jobs: {quota.active_jobs_count}</span>
              </div>
              <div className="w-full bg-slate-800 h-2 rounded-full overflow-hidden flex">
                <div
                  className="bg-indigo-500 h-full transition-all"
                  style={{
                    width: `${Math.min(100, (quota.used_seconds / (quota.total_quota_seconds || 1)) * 100)}%`,
                  }}
                  title={`Used: ${quota.used_seconds}s`}
                />
                <div
                  className="bg-amber-400 h-full transition-all animate-pulse"
                  style={{
                    width: `${Math.min(100, (quota.reserved_seconds / (quota.total_quota_seconds || 1)) * 100)}%`,
                  }}
                  title={`Reserved: ${quota.reserved_seconds}s`}
                />
              </div>
            </div>
          </div>
        )}

        {/* Creation Workspace Grid */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-8">
          {/* Left Form Column (7 cols) */}
          <div className="lg:col-span-7 space-y-6">
            <div className="p-6 rounded-2xl bg-[#0e111a] border border-slate-800 shadow-xl space-y-6">
              {/* Mode Toggle */}
              <div className="flex p-1 bg-[#131722] rounded-xl border border-slate-800">
                <button
                  type="button"
                  onClick={() => setMode("text")}
                  className={`flex-1 flex items-center justify-center gap-2 py-2 rounded-lg text-xs font-semibold transition-all ${
                    mode === "text"
                      ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/30"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  <Video className="h-3.5 w-3.5" />
                  <span>Text to Video</span>
                </button>
                <button
                  type="button"
                  onClick={() => setMode("image")}
                  className={`flex-1 flex items-center justify-center gap-2 py-2 rounded-lg text-xs font-semibold transition-all ${
                    mode === "image"
                      ? "bg-indigo-600 text-white shadow-md shadow-indigo-600/30"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  <ImageIcon className="h-3.5 w-3.5" />
                  <span>Image to Video</span>
                </button>
              </div>

              {/* Text to Video Form */}
              {mode === "text" && (
                <form onSubmit={handleTextSubmit} className="space-y-5">
                  <div className="space-y-1.5">
                    <div className="flex justify-between items-center text-xs">
                      <label className="font-semibold text-slate-300">
                        Prompt <span className="text-rose-400">*</span>
                      </label>
                      <span className="text-slate-500">{prompt.length} / 1000</span>
                    </div>
                    <textarea
                      rows={4}
                      value={prompt}
                      onChange={(e) => setPrompt(e.target.value)}
                      placeholder="Cinematic drone shot over a bustling Lagos market at sunset, warm golden light, vibrant fabrics, 4k ultra-detailed photorealistic..."
                      className="w-full px-4 py-3 bg-[#131722] border border-slate-800 rounded-xl text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition-colors resize-none"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <div className="flex justify-between items-center text-xs">
                      <label className="font-semibold text-slate-400">Negative Prompt (Optional)</label>
                      <span className="text-slate-500">{negativePrompt.length} / 500</span>
                    </div>
                    <input
                      type="text"
                      value={negativePrompt}
                      onChange={(e) => setNegativePrompt(e.target.value)}
                      placeholder="blurry, distorted, grainy, low resolution, artifacts"
                      className="w-full px-4 py-2.5 bg-[#131722] border border-slate-800 rounded-xl text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition-colors"
                    />
                  </div>

                  {/* Settings Grid */}
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 pt-1">
                    {/* Aspect Ratio */}
                    <div className="space-y-1.5">
                      <label className="text-xs font-semibold text-slate-400">Aspect Ratio</label>
                      <select
                        value={aspectRatio}
                        onChange={(e) => setAspectRatio(e.target.value as AIAspectRatio)}
                        className="w-full px-3 py-2 bg-[#131722] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500 cursor-pointer"
                      >
                        <option value="16:9">16:9 (Landscape)</option>
                        <option value="9:16">9:16 (Vertical / Reels)</option>
                        <option value="1:1">1:1 (Square)</option>
                        <option value="4:5">4:5 (Social Portrait)</option>
                      </select>
                    </div>

                    {/* Duration */}
                    <div className="space-y-1.5">
                      <div className="flex justify-between text-xs text-slate-400 font-semibold">
                        <label>Duration</label>
                        <span className="text-indigo-400">{duration.toFixed(0)}s</span>
                      </div>
                      <select
                        value={duration}
                        onChange={(e) => setDuration(parseFloat(e.target.value))}
                        className="w-full px-3 py-2 bg-[#131722] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500 cursor-pointer"
                      >
                        <option value="5">5.0 seconds</option>
                        <option value="10">10.0 seconds</option>
                        <option value="15">15.0 seconds</option>
                      </select>
                    </div>

                    {/* Resolution */}
                    <div className="space-y-1.5">
                      <label className="text-xs font-semibold text-slate-400">Resolution</label>
                      <select
                        value={resolution}
                        onChange={(e) => setResolution(e.target.value as AIResolution)}
                        className="w-full px-3 py-2 bg-[#131722] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500 cursor-pointer"
                      >
                        <option value="720p">720p (HD)</option>
                        <option value="1080p">1080p (Full HD)</option>
                        <option value="4k">4k (Ultra HD)</option>
                      </select>
                    </div>
                  </div>

                  {/* Project Association */}
                  {projects.length > 0 && (
                    <div className="space-y-1.5">
                      <label className="text-xs font-semibold text-slate-400">
                        Associate with Project (Optional)
                      </label>
                      <select
                        value={selectedProjectId}
                        onChange={(e) => setSelectedProjectId(e.target.value)}
                        className="w-full px-3 py-2 bg-[#131722] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500 cursor-pointer"
                      >
                        <option value="">None (Standalone Clip)</option>
                        {projects.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.title} ({p.aspect_ratio})
                          </option>
                        ))}
                      </select>
                    </div>
                  )}

                  {/* Submit Button */}
                  <button
                    type="submit"
                    disabled={isSubmitting || !prompt.trim()}
                    className="w-full py-3 px-4 bg-indigo-600 hover:bg-indigo-500 disabled:bg-indigo-900/50 disabled:cursor-not-allowed text-white font-semibold rounded-xl text-xs flex items-center justify-center gap-2 shadow-lg shadow-indigo-600/25 transition-all hover:scale-[1.01] active:scale-[0.99]"
                  >
                    {isSubmitting ? (
                      <>
                        <RefreshCw className="h-4 w-4 animate-spin" />
                        <span>Submitting Request...</span>
                      </>
                    ) : (
                      <>
                        <Sparkles className="h-4 w-4" />
                        <span>Generate Video ({duration}s Allowance)</span>
                      </>
                    )}
                  </button>
                </form>
              )}

              {/* Image to Video Form */}
              {mode === "image" && (
                <form onSubmit={handleImageSubmit} className="space-y-5">
                  {/* Image Picker / Dropzone */}
                  <div className="space-y-2">
                    <label className="text-xs font-semibold text-slate-300">
                      Source Image <span className="text-rose-400">*</span>
                    </label>

                    {selectedImagePreview ? (
                      <div className="relative rounded-xl overflow-hidden border border-slate-700 bg-black max-h-48 flex items-center justify-center group">
                        <img
                          src={selectedImagePreview}
                          alt="Source preview"
                          className="max-h-48 object-contain"
                        />
                        <button
                          type="button"
                          onClick={() => {
                            setSelectedImageAssetId("");
                            setSelectedImagePreview(null);
                          }}
                          className="absolute top-2 right-2 p-1.5 rounded-lg bg-black/70 hover:bg-rose-600 text-white transition-colors"
                          title="Remove Image"
                        >
                          <XCircle className="h-4 w-4" />
                        </button>
                      </div>
                    ) : (
                      <div className="grid grid-cols-2 gap-3">
                        <button
                          type="button"
                          onClick={() => setShowImageSelector(true)}
                          className="p-4 rounded-xl border border-dashed border-slate-700 hover:border-indigo-500/60 bg-[#131722] text-center space-y-2 transition-all hover:bg-slate-800/40"
                        >
                          <FolderOpen className="h-5 w-5 mx-auto text-indigo-400" />
                          <span className="text-xs font-semibold block text-slate-300">
                            Choose from Library
                          </span>
                        </button>

                        <button
                          type="button"
                          onClick={() => imageInputRef.current?.click()}
                          disabled={isUploadingImage}
                          className="p-4 rounded-xl border border-dashed border-slate-700 hover:border-indigo-500/60 bg-[#131722] text-center space-y-2 transition-all hover:bg-slate-800/40"
                        >
                          <ImageIcon className="h-5 w-5 mx-auto text-purple-400" />
                          <span className="text-xs font-semibold block text-slate-300">
                            {isUploadingImage ? "Uploading..." : "Upload New Image"}
                          </span>
                        </button>
                        <input
                          ref={imageInputRef}
                          type="file"
                          accept="image/*"
                          className="hidden"
                          onChange={(e) => {
                            if (e.target.files?.[0]) handleImageUpload(e.target.files[0]);
                          }}
                        />
                      </div>
                    )}
                  </div>

                  {/* Motion Prompt */}
                  <div className="space-y-1.5">
                    <div className="flex justify-between items-center text-xs">
                      <label className="font-semibold text-slate-300">
                        Motion Prompt <span className="text-rose-400">*</span>
                      </label>
                      <span className="text-slate-500">{prompt.length} / 1000</span>
                    </div>
                    <textarea
                      rows={3}
                      value={prompt}
                      onChange={(e) => setPrompt(e.target.value)}
                      placeholder="Slow cinematic push-in camera, gentle ocean breeze moving the fabric, natural lighting..."
                      className="w-full px-4 py-3 bg-[#131722] border border-slate-800 rounded-xl text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 transition-colors resize-none"
                    />
                  </div>

                  {/* Duration & Resolution */}
                  <div className="grid grid-cols-2 gap-4">
                    <div className="space-y-1.5">
                      <label className="text-xs font-semibold text-slate-400">Duration</label>
                      <select
                        value={duration}
                        onChange={(e) => setDuration(parseFloat(e.target.value))}
                        className="w-full px-3 py-2 bg-[#131722] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500"
                      >
                        <option value="5">5.0 seconds</option>
                        <option value="10">10.0 seconds</option>
                      </select>
                    </div>

                    <div className="space-y-1.5">
                      <label className="text-xs font-semibold text-slate-400">Resolution</label>
                      <select
                        value={resolution}
                        onChange={(e) => setResolution(e.target.value as AIResolution)}
                        className="w-full px-3 py-2 bg-[#131722] border border-slate-800 rounded-xl text-xs text-slate-200 focus:outline-none focus:border-indigo-500"
                      >
                        <option value="720p">720p (HD)</option>
                        <option value="1080p">1080p (Full HD)</option>
                      </select>
                    </div>
                  </div>

                  {/* Submit Button */}
                  <button
                    type="submit"
                    disabled={isSubmitting || !prompt.trim() || !selectedImageAssetId}
                    className="w-full py-3 px-4 bg-indigo-600 hover:bg-indigo-500 disabled:bg-indigo-900/50 disabled:cursor-not-allowed text-white font-semibold rounded-xl text-xs flex items-center justify-center gap-2 shadow-lg shadow-indigo-600/25 transition-all"
                  >
                    {isSubmitting ? (
                      <>
                        <RefreshCw className="h-4 w-4 animate-spin" />
                        <span>Submitting Request...</span>
                      </>
                    ) : (
                      <>
                        <Sparkles className="h-4 w-4" />
                        <span>Animate Image ({duration}s Allowance)</span>
                      </>
                    )}
                  </button>
                </form>
              )}
            </div>
          </div>

          {/* Right Status / Monitor Column (5 cols) */}
          <div className="lg:col-span-5 space-y-6">
            {activeJob ? (
              <div className="p-6 rounded-2xl bg-[#0e111a] border border-slate-800 shadow-xl space-y-5">
                <div className="flex items-center justify-between">
                  <h3 className="font-bold text-sm text-white flex items-center gap-2">
                    <Film className="h-4 w-4 text-indigo-400" />
                    <span>Generation Monitor</span>
                  </h3>
                  <div
                    className={`px-2.5 py-1 rounded-full text-xs font-semibold border ${
                      getStatusBadge(activeJob.status).color
                    }`}
                  >
                    {getStatusBadge(activeJob.status).label}
                  </div>
                </div>

                {/* Progress Visualizer */}
                <div className="space-y-2">
                  <div className="flex justify-between text-xs text-slate-400">
                    <span>Lifecycle State</span>
                    <span className="font-semibold text-white">
                      {activeJob.progress_percentage > 0
                        ? `${activeJob.progress_percentage}%`
                        : "Synchronizing..."}
                    </span>
                  </div>
                  <div className="w-full bg-slate-800 h-2.5 rounded-full overflow-hidden">
                    {activeJob.progress_percentage > 0 ? (
                      <div
                        className="bg-gradient-to-r from-indigo-500 to-emerald-400 h-full transition-all duration-300"
                        style={{ width: `${activeJob.progress_percentage}%` }}
                      />
                    ) : (
                      <div className="bg-indigo-600/50 h-full w-full animate-pulse" />
                    )}
                  </div>
                </div>

                {/* Job Metadata Details */}
                <div className="space-y-2 text-xs bg-[#131722] p-3.5 rounded-xl border border-slate-800/80">
                  <div className="text-slate-300 line-clamp-2">
                    <span className="text-slate-500 font-semibold mr-1">Prompt:</span>
                    {activeJob.prompt}
                  </div>
                  <div className="flex justify-between text-slate-400 pt-1">
                    <span>Duration: {activeJob.requested_duration}s</span>
                    <span>Ratio: {activeJob.aspect_ratio}</span>
                    <span>Res: {activeJob.requested_resolution}</span>
                  </div>
                  <div className="flex justify-between text-slate-500 pt-1 border-t border-slate-800 text-[11px]">
                    <span>Provider: {activeJob.provider}</span>
                    <span>Job ID: {activeJob.id.slice(0, 8)}...</span>
                  </div>
                </div>

                {/* Terminal State Handling */}
                {activeJob.status === "COMPLETED" && (
                  <div className="space-y-3 pt-2">
                    <div className="p-3 bg-emerald-950/30 border border-emerald-500/20 rounded-xl space-y-1.5">
                      <div className="flex items-center gap-2 text-xs font-semibold text-emerald-400">
                        <CheckCircle2 className="h-4 w-4" />
                        <span>Generation Complete</span>
                      </div>
                      <p className="text-[11px] text-slate-300 leading-relaxed">
                        Video rendering finished. Storage reference:{" "}
                        <code className="text-emerald-300 text-[10px] break-all">
                          {activeJob.storage_key}
                        </code>
                      </p>
                      {activeJob.storage_key?.startsWith("mock://") && (
                        <div className="inline-flex items-center gap-1.5 text-[10px] font-semibold text-amber-300 bg-amber-500/10 px-2 py-0.5 rounded border border-amber-500/20 mt-1">
                          <Info className="h-3 w-3" />
                          <span>Synthetic Mock Output (Test Engine)</span>
                        </div>
                      )}
                    </div>

                    <div className="flex flex-col gap-2">
                      <button
                        onClick={() => handleSaveToLibrary(activeJob.id)}
                        disabled={isSavingAsset || savedAssetId !== null}
                        className="w-full py-2.5 px-3 bg-emerald-600 hover:bg-emerald-500 disabled:bg-emerald-900/40 disabled:cursor-not-allowed text-white font-semibold rounded-xl text-xs flex items-center justify-center gap-2 transition-all"
                      >
                        {isSavingAsset ? (
                          <>
                            <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                            <span>Adding to Media Library...</span>
                          </>
                        ) : savedAssetId ? (
                          <>
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            <span>Saved in Library</span>
                          </>
                        ) : (
                          <>
                            <FolderOpen className="h-3.5 w-3.5" />
                            <span>Save to Media Library</span>
                          </>
                        )}
                      </button>

                      {activeJob.project_id && (
                        <Link
                          href={`/editor/${activeJob.project_id}`}
                          className="w-full py-2.5 px-3 bg-[#131722] hover:bg-slate-800 text-slate-200 font-semibold rounded-xl text-xs flex items-center justify-center gap-2 border border-slate-700 transition-all"
                        >
                          <ExternalLink className="h-3.5 w-3.5 text-indigo-400" />
                          <span>Open in Timeline Editor</span>
                        </Link>
                      )}
                    </div>
                  </div>
                )}

                {activeJob.status === "FAILED" && (
                  <div className="p-3.5 bg-rose-950/30 border border-rose-500/20 rounded-xl space-y-1.5">
                    <div className="flex items-center gap-2 text-xs font-semibold text-rose-400">
                      <AlertCircle className="h-4 w-4" />
                      <span>Generation Failed</span>
                    </div>
                    <p className="text-xs text-rose-300">
                      {activeJob.error_message || "The AI rendering provider encountered an unrecoverable error."}
                    </p>
                    {activeJob.error_code && (
                      <span className="text-[10px] text-slate-500 font-mono">
                        Code: {activeJob.error_code}
                      </span>
                    )}
                  </div>
                )}

                {activeJob.status === "CANCELLED" && (
                  <div className="p-3.5 bg-slate-800/40 border border-slate-700 rounded-xl text-xs text-slate-400">
                    This job was cancelled. Reserved quota seconds have been restored to your balance.
                  </div>
                )}

                {/* Cancel Button */}
                {isJobCancellable && (
                  <button
                    onClick={() => handleCancelJob(activeJob.id)}
                    disabled={isCancelling}
                    className="w-full py-2.5 px-3 border border-rose-500/30 hover:border-rose-500/60 bg-rose-500/10 hover:bg-rose-500/20 text-rose-300 font-semibold rounded-xl text-xs flex items-center justify-center gap-2 transition-all"
                  >
                    {isCancelling ? (
                      <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5" />
                    )}
                    <span>Cancel Generation (Release Quota)</span>
                  </button>
                )}
              </div>
            ) : (
              <div className="p-8 rounded-2xl bg-[#0e111a] border border-slate-800 text-center space-y-3">
                <div className="h-10 w-10 mx-auto rounded-xl bg-slate-800/80 flex items-center justify-center text-slate-400">
                  <Film className="h-5 w-5" />
                </div>
                <h4 className="font-semibold text-sm text-white">No In-Flight Generation</h4>
                <p className="text-xs text-slate-400 leading-relaxed max-w-xs mx-auto">
                  Submit a prompt using the studio panel to track generation progress through all 8 lifecycle states.
                </p>
              </div>
            )}
          </div>
        </div>

        {/* Job History Table */}
        <div className="p-6 rounded-2xl bg-[#0e111a] border border-slate-800 shadow-xl space-y-4">
          <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
            <div>
              <h3 className="font-bold text-sm text-white flex items-center gap-2">
                <Clock className="h-4 w-4 text-indigo-400" />
                <span>Job History & Outputs</span>
              </h3>
              <p className="text-xs text-slate-400">
                Inspect previously generated scenes, diagnostic codes, and import to your media library
              </p>
            </div>

            {/* Filter Pills */}
            <div className="flex items-center gap-1.5 p-1 bg-[#131722] rounded-xl border border-slate-800 text-xs">
              {["ALL", "COMPLETED", "PROCESSING", "FAILED", "CANCELLED"].map((f) => (
                <button
                  key={f}
                  onClick={() => setStatusFilter(f)}
                  className={`px-3 py-1 rounded-lg text-xs font-semibold transition-all ${
                    statusFilter === f
                      ? "bg-slate-800 text-white shadow-sm"
                      : "text-slate-400 hover:text-white"
                  }`}
                >
                  {f}
                </button>
              ))}
            </div>
          </div>

          {filteredHistory.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-500">
              No generation jobs found matching the selected filter.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-800 text-slate-400 uppercase tracking-wider text-[10px]">
                    <th className="py-3 px-4 font-semibold">Prompt</th>
                    <th className="py-3 px-3 font-semibold">Mode</th>
                    <th className="py-3 px-3 font-semibold">Duration</th>
                    <th className="py-3 px-3 font-semibold">Status</th>
                    <th className="py-3 px-3 font-semibold">Date</th>
                    <th className="py-3 px-4 font-semibold text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {filteredHistory.map((job) => {
                    const badge = getStatusBadge(job.status);
                    return (
                      <tr key={job.id} className="hover:bg-slate-800/20 transition-colors">
                        <td className="py-3 px-4 max-w-xs font-medium text-slate-200">
                          <p className="line-clamp-1">{job.prompt}</p>
                          <span className="text-[10px] text-slate-500 font-mono">
                            {job.id.slice(0, 8)}...
                          </span>
                        </td>
                        <td className="py-3 px-3 text-slate-400">
                          {job.generation_mode === "IMAGE_TO_VIDEO" ? "Image" : "Text"}
                        </td>
                        <td className="py-3 px-3 text-slate-300">
                          {job.output_duration || job.requested_duration}s ({job.aspect_ratio})
                        </td>
                        <td className="py-3 px-3">
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${badge.color}`}
                          >
                            {badge.label}
                          </span>
                        </td>
                        <td className="py-3 px-3 text-slate-500 text-[11px]">
                          {new Date(job.created_at).toLocaleDateString()}
                        </td>
                        <td className="py-3 px-4 text-right space-x-2">
                          <button
                            onClick={() => setActiveJob(job)}
                            className="px-2.5 py-1 rounded bg-[#131722] hover:bg-slate-700 text-slate-300 hover:text-white transition-colors"
                          >
                            Inspect
                          </button>
                          {job.status === "COMPLETED" && (
                            <button
                              onClick={() => handleSaveToLibrary(job.id)}
                              className="px-2.5 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600 text-emerald-300 hover:text-white border border-emerald-500/30 transition-colors"
                            >
                              Add to Library
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </main>

      {/* Media Library Image Selector Modal */}
      {showImageSelector && (
        <div className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-4">
          <div className="bg-[#0e111a] border border-slate-800 rounded-2xl max-w-2xl w-full p-6 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-3">
              <h3 className="font-bold text-sm text-white flex items-center gap-2">
                <FolderOpen className="h-4 w-4 text-indigo-400" />
                <span>Select Source Image from Library</span>
              </h3>
              <button
                onClick={() => setShowImageSelector(false)}
                className="text-slate-400 hover:text-white"
              >
                <XCircle className="h-5 w-5" />
              </button>
            </div>

            <div className="max-h-80 overflow-y-auto grid grid-cols-2 sm:grid-cols-3 gap-3">
              {libraryAssets
                .filter((a) => a.mime_type?.startsWith("image/"))
                .map((asset) => (
                  <button
                    key={asset.id}
                    type="button"
                    onClick={() => {
                      setSelectedImageAssetId(asset.id);
                      setSelectedImagePreview(withMediaToken(asset.thumbnail_url || asset.proxy_url) || null);
                      setShowImageSelector(false);
                    }}
                    className={`p-2 rounded-xl border text-left space-y-1.5 transition-all ${
                      selectedImageAssetId === asset.id
                        ? "border-indigo-500 bg-indigo-950/30"
                        : "border-slate-800 hover:border-slate-700 bg-[#131722]"
                    }`}
                  >
                    <div className="h-24 rounded-lg bg-black flex items-center justify-center overflow-hidden">
                      {asset.thumbnail_url || asset.proxy_url ? (
                        <img
                          src={withMediaToken(asset.thumbnail_url || asset.proxy_url)}
                          alt={asset.file_name}
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <ImageIcon className="h-6 w-6 text-slate-600" />
                      )}
                    </div>
                    <p className="text-[11px] font-semibold text-slate-300 truncate">
                      {asset.file_name}
                    </p>
                  </button>
                ))}
            </div>

            {libraryAssets.filter((a) => a.mime_type?.startsWith("image/")).length === 0 && (
              <div className="text-center py-8 text-xs text-slate-500 space-y-2">
                <p>No image assets found in your Cloud Media Library.</p>
                <p className="text-slate-400">
                  Upload an image directly using the button on the studio form.
                </p>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

