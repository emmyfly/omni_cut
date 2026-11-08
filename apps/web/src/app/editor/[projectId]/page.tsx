"use client";

import React, { useEffect, useRef, useState, useCallback } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  Film,
  ArrowLeft,
  Play,
  Pause,
  RotateCcw,
  Scissors,
  Trash2,
  ZoomIn,
  ZoomOut,
  Save,
  Download,
  UploadCloud,
  Volume2,
  VolumeX,
  Subtitles,
  Sparkles,
  Crop,
  Layers,
  CheckCircle2,
  AlertCircle,
  FileVideo,
  Clock,
  Plus,
  Undo2,
  Redo2,
  Sliders
} from "lucide-react";

import { useTimelineStore } from "../../../stores/useTimelineStore";
import { 
  fetchProject, 
  fetchTimeline, 
  fetchProjectAssets, 
  saveTimeline,
  initAssetUpload,
  uploadAssetDirectStream,
  removeSilence,
  generateCaptions,
  renderExport,
  reduceNoise,
  applyFormatPreset,
  generateEditPlan,
  applyEditPlan,
  rejectEditPlan,
  submitRenderJob,
  getRenderJobStatus,
  cancelRenderJob,
  getExportDetails,
  apiTrimClip,
  apiToggleMute,
  apiUpdateCanvas,
  EditPlanResponse,
  getAssetMediaUrl,
  isImageAsset
} from "../../../lib/api";
import { Asset, Clip, Track } from "../../../types/timeline";

function formatTimecode(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  const frames = Math.floor((seconds % 1) * 30);
  return `${mins.toString().padStart(2, "0")}:${secs.toString().padStart(2, "0")}:${frames.toString().padStart(2, "0")}`;
}

export default function VideoEditorPage() {
  const params = useParams();
  const projectId = params.projectId as string;

  const {
    project,
    timeline,
    assets,
    currentTime,
    isPlaying,
    zoom,
    selectedClipId,
    activeTool,
    isDirty,
    canUndo,
    canRedo,
    setProject,
    setTimeline,
    setAssets,
    setCurrentTime,
    setIsPlaying,
    setZoom,
    setSelectedClipId,
    setActiveTool,
    addClipToTrack,
    assignAssetToClip,
    splitClipAtPlayhead,
    deleteSelectedClip,
    trimClip,
    resetClipTrim,
    toggleTrackMute,
    setClipVolume,
    toggleClipMute,
    setCanvasAspectRatio,
    undo,
    redo,
  } = useTimelineStore();

  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [saveSuccess, setSaveSuccess] = useState(false);
  const [mediaError, setMediaError] = useState<string | null>(null);
  
  // Upload State
  const [showUploadModal, setShowUploadModal] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadStatusText, setUploadStatusText] = useState("");

  // Export State
  const [showExportModal, setShowExportModal] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [exportQuality, setExportQuality] = useState<number>(22);
  const [exportAudioBitrate, setExportAudioBitrate] = useState<string>("192k");
  const [exportAspectRatio, setExportAspectRatio] = useState<string>("16:9");
  const [exportResolution, setExportResolution] = useState<string>("1080p");
  const [exportFps, setExportFps] = useState<number>(30);
  const [exportDenoise, setExportDenoise] = useState<boolean>(false);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [renderProgress, setRenderProgress] = useState<number>(0);
  const [renderStage, setRenderStage] = useState<string>("");
  const [renderError, setRenderError] = useState<string | null>(null);
  const [exportResult, setExportResult] = useState<{
    download_url: string;
    file_size_mb: number;
    duration_seconds: number;
    width: number;
    height: number;
  } | null>(null);

  // Audio Noise Reduction State
  const [noiseReductionDb, setNoiseReductionDb] = useState<number>(12);
  const [isDenoising, setIsDenoising] = useState<boolean>(false);

  // Operation Feedback
  const [toastMessage, setToastMessage] = useState<string | null>(null);

  // AI Prompt State
  const [aiPrompt, setAiPrompt] = useState("");
  const [isAiThinking, setIsAiThinking] = useState(false);
  const [proposedPlan, setProposedPlan] = useState<EditPlanResponse | null>(null);

  const videoRef = useRef<HTMLVideoElement>(null);
  const timelineContainerRef = useRef<HTMLDivElement>(null);

  // Identify active video track and clip at playhead
  const videoTrack = timeline?.tracks.find((t) => t.type === "video");
  const activeClip = videoTrack?.clips.find(
    (c) => currentTime >= c.timeline_in && currentTime < c.timeline_out
  ) || (selectedClipId ? videoTrack?.clips.find((c) => c.id === selectedClipId) : videoTrack?.clips[0]);

  const activeAsset = activeClip ? assets.find((a) => a.id === activeClip.asset_id) : null;

  // Selected clip for inspector
  const selectedClip = timeline?.tracks
    .flatMap((t) => t.clips)
    .find((c) => c.id === selectedClipId);
  const selectedClipAsset = assets.find((a) => a.id === selectedClip?.asset_id);

  // Initial Load & Project Restoration
  useEffect(() => {
    async function loadEditorData() {
      setIsLoading(true);
      setMediaError(null);
      try {
        const [projData, tlData, assetsData] = await Promise.all([
          fetchProject(projectId).catch(() => ({
            id: projectId,
            title: "Nigerian Tech & Culture Showcase",
            aspect_ratio: "16:9" as const,
            target_width: 1920,
            target_height: 1080,
            target_fps: 30,
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
          })),
          fetchTimeline(projectId).catch(() => ({
            id: "tl-mock",
            version: 1,
            duration_seconds: 0.0,
            tracks_data: {
              version: 1,
              canvas: { width: 1920, height: 1080, fps: 30, aspect_ratio: "16:9" as const },
              duration_seconds: 0.0,
              tracks: [
                {
                  id: "trk_video_1",
                  name: "Main Video Track",
                  type: "video" as const,
                  muted: false,
                  locked: false,
                  order: 0,
                  clips: [],
                },
                {
                  id: "trk_audio_1",
                  name: "Master Audio",
                  type: "audio" as const,
                  muted: false,
                  locked: false,
                  order: 1,
                  clips: [],
                },
                {
                  id: "trk_caption_1",
                  name: "Animated Captions",
                  type: "caption" as const,
                  muted: false,
                  locked: false,
                  order: 2,
                  clips: [],
                  cues: [],
                }
              ],
            },
          })),
          fetchProjectAssets(projectId).catch(() => []),
        ]);

        setProject(projData);
        setTimeline(tlData.tracks_data);
        setAssets(assetsData);

        // If the timeline has clips, set current time to start of first clip
        if (tlData.tracks_data.tracks[0]?.clips[0]) {
          setSelectedClipId(tlData.tracks_data.tracks[0].clips[0].id);
        }
      } catch (err) {
        console.error("Failed to initialize editor:", err);
      } finally {
        setIsLoading(false);
      }
    }
    loadEditorData();
  }, [projectId, setProject, setTimeline, setAssets, setSelectedClipId]);

  // Synchronize HTML5 video element with timeline playhead
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !activeClip) return;

    // Track or clip mute
    const isTrackMuted = videoTrack?.muted || false;
    const isClipMuted = (activeClip.volume ?? 1.0) === 0;
    video.muted = isTrackMuted || isClipMuted;
    if (!video.muted) {
      video.volume = Math.max(0, Math.min(1.0, activeClip.volume ?? 1.0));
    }

    const clipOffset = Math.max(0, currentTime - activeClip.timeline_in);
    const targetSourceTime = activeClip.source_in + clipOffset * (activeClip.speed || 1.0);

    // Seek video if out of sync
    if (Math.abs(video.currentTime - targetSourceTime) > 0.3) {
      try {
        video.currentTime = targetSourceTime;
      } catch (e) {
        // Ignored if video not ready
      }
    }

    if (isPlaying) {
      if (video.currentTime >= activeClip.source_out) {
        video.currentTime = activeClip.source_in;
      }
      video.play().catch(() => {});
    } else {
      if (!video.paused) video.pause();
    }
  }, [isPlaying, currentTime, activeClip, videoTrack?.muted]);

  // Keyboard Shortcuts (Space: Play/Pause, S: Split, Delete: Remove, Ctrl+Z: Undo, Ctrl+Y: Redo)
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;

      if ((e.metaKey || e.ctrlKey) && e.key === "z") {
        e.preventDefault();
        if (e.shiftKey) {
          redo();
        } else {
          undo();
        }
      } else if ((e.metaKey || e.ctrlKey) && e.key === "y") {
        e.preventDefault();
        redo();
      } else if (e.code === "Space") {
        e.preventDefault();
        setIsPlaying(!isPlaying);
      } else if (e.code === "KeyS") {
        e.preventDefault();
        splitClipAtPlayhead();
      } else if (e.code === "Delete" || e.code === "Backspace") {
        e.preventDefault();
        deleteSelectedClip();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isPlaying, setIsPlaying, splitClipAtPlayhead, deleteSelectedClip, undo, redo]);

  // Video Playhead Clock Loop
  useEffect(() => {
    let animId: number;
    if (isPlaying) {
      const startTime = performance.now();
      const initialTime = currentTime;
      const totalDuration = timeline?.duration_seconds || 10;

      const updateClock = (now: number) => {
        const elapsed = (now - startTime) / 1000;
        const nextTime = initialTime + elapsed;
        if (nextTime >= totalDuration) {
          setCurrentTime(0);
          setIsPlaying(false);
        } else {
          setCurrentTime(nextTime);
          animId = requestAnimationFrame(updateClock);
        }
      };
      animId = requestAnimationFrame(updateClock);
    }
    return () => cancelAnimationFrame(animId);
  }, [isPlaying, currentTime, timeline?.duration_seconds, setCurrentTime, setIsPlaying]);

  // Save Timeline Handler
  const handleSaveTimeline = async () => {
    if (!timeline) return;
    setIsSaving(true);
    try {
      await saveTimeline(projectId, timeline, "Manual studio update");
      setSaveSuccess(true);
      setToastMessage("Project and timeline saved to database!");
      setTimeout(() => setSaveSuccess(false), 2500);
    } catch (err: any) {
      console.error("Save error:", err);
      setToastMessage(err.message || "Failed to save project");
    } finally {
      setIsSaving(false);
    }
  };

  // Upload handler with real-time stream progress & ingestion
  const handleFileUpload = async (file: File) => {
    setIsUploading(true);
    setUploadProgress(0);
    setUploadStatusText("Initializing upload...");
    try {
      const initRes = await initAssetUpload({
        project_id: projectId,
        file_name: file.name,
        file_size_bytes: file.size,
        mime_type: file.type || "video/mp4",
      });

      setUploadStatusText("Uploading video stream...");
      const completeAsset = await uploadAssetDirectStream(initRes.asset_id, file, (percent) => {
        setUploadProgress(percent);
        setUploadStatusText(`Uploading (${percent}%)...`);
      });

      setUploadProgress(100);
      setUploadStatusText("Asset ready!");
      setAssets([completeAsset, ...assets]);

      // Automatically add to timeline
      addClipToTrack(completeAsset, "video");
      setSelectedClipId(completeAsset.id);
      setActiveTool("trim");
      setToastMessage(`Asset ${file.name} uploaded and added to timeline!`);

      setTimeout(() => {
        setShowUploadModal(false);
        setIsUploading(false);
        setUploadProgress(0);
      }, 1000);
    } catch (err: any) {
      console.error("Upload error:", err);
      setUploadStatusText("Upload failed: " + (err.message || "Network error"));
      setIsUploading(false);
    }
  };

  // Trigger Master Export Render via Background Job
  const handleTriggerExport = async () => {
    setShowExportModal(true);
    setIsExporting(true);
    setRenderError(null);
    setExportResult(null);
    setRenderProgress(5);
    setRenderStage("Submitting background render job...");

    try {
      let width = 1920;
      let height = 1080;
      if (exportAspectRatio === "9:16") {
        width = exportResolution === "720p" ? 720 : 1080;
        height = exportResolution === "720p" ? 1280 : 1920;
      } else if (exportAspectRatio === "1:1") {
        width = exportResolution === "720p" ? 720 : 1080;
        height = exportResolution === "720p" ? 720 : 1080;
      } else {
        width = exportResolution === "720p" ? 1280 : 1920;
        height = exportResolution === "720p" ? 720 : 1080;
      }

      const jobResp = await submitRenderJob({
        project_id: projectId,
        aspect_ratio: exportAspectRatio,
        crf: exportQuality,
        audio_bitrate: exportAudioBitrate,
        fps: exportFps,
        width,
        height,
        enable_denoise: exportDenoise,
      });

      setActiveJobId(jobResp.job_id);
      setRenderStage("Job queued, waiting for worker...");

      // Poll job status until completed
      const pollInterval = setInterval(async () => {
        try {
          const status = await getRenderJobStatus(jobResp.job_id);
          setRenderProgress(status.progress_percentage || 10);
          if (status.result_data?.stage) {
            setRenderStage(status.result_data.stage);
          }

          if (status.status === "completed") {
            clearInterval(pollInterval);
            setIsExporting(false);
            setExportResult({
              download_url: status.result_data.download_url,
              file_size_mb: status.result_data.file_size_mb,
              duration_seconds: status.result_data.duration_seconds,
              width: status.result_data.width,
              height: status.result_data.height,
            });
            setToastMessage("Master render exported successfully!");
          } else if (status.status === "failed") {
            clearInterval(pollInterval);
            setIsExporting(false);
            setRenderError(status.error_message || "Rendering pipeline failed");
            setToastMessage("Rendering failed: " + (status.error_message || "Unknown error"));
          } else if (status.status === "cancelled") {
            clearInterval(pollInterval);
            setIsExporting(false);
            setRenderStage("Render was cancelled");
            setToastMessage("Render job cancelled");
          }
        } catch (pollErr) {
          // Keep polling
        }
      }, 1000);
    } catch (err: any) {
      setIsExporting(false);
      setRenderError(err.message || "Failed to start render");
      setToastMessage(err.message || "Export render failed");
    }
  };

  const handleCancelRender = async () => {
    if (!activeJobId) return;
    try {
      await cancelRenderJob(activeJobId);
      setIsExporting(false);
      setRenderStage("Render cancelled by user");
      setToastMessage("Render job cancelled");
    } catch (err: any) {
      setToastMessage(err.message || "Failed to cancel render");
    }
  };

  const handleApplyFormatPreset = async (preset: string) => {
    try {
      setCanvasAspectRatio(preset as any);
      setToastMessage(`Canvas set to ${preset}`);
      await apiUpdateCanvas(projectId, { aspect_ratio: preset });
    } catch (err: any) {
      setToastMessage(err.message || "Failed to update canvas preset");
    }
  };

  const handleGenerateAiPlan = async (isFollowUp: boolean = false) => {
    if (!aiPrompt.trim()) return;
    setIsAiThinking(true);
    try {
      const parentId = isFollowUp && proposedPlan ? proposedPlan.id : undefined;
      const plan = await generateEditPlan(projectId, aiPrompt, parentId);
      setProposedPlan(plan);
      if (plan.needs_clarification) {
        setToastMessage("AI requires clarification on your instruction.");
      } else {
        setToastMessage(parentId ? "Follow-up plan updated!" : "AI Edit Plan compiled successfully!");
      }
    } catch (err: any) {
      setToastMessage(err.message || "Failed to generate AI plan");
    } finally {
      setIsAiThinking(false);
    }
  };

  const handleApplyAiPlan = async () => {
    if (!proposedPlan) return;
    setIsAiThinking(true);
    try {
      const res = await applyEditPlan(proposedPlan.id);
      setTimeline(res.timeline.tracks_data);
      setProposedPlan(null);
      setAiPrompt("");
      setToastMessage(res.message || "AI Edit Plan applied to timeline!");
    } catch (err: any) {
      setToastMessage(err.message || "Failed to apply AI plan");
    } finally {
      setIsAiThinking(false);
    }
  };

  const handleRejectAiPlan = async () => {
    if (!proposedPlan) return;
    try {
      await rejectEditPlan(proposedPlan.id);
      setProposedPlan(null);
      setToastMessage("AI Edit Plan rejected.");
    } catch (err: any) {
      setProposedPlan(null);
    }
  };

  // Calculate current caption text
  const currentCaption = timeline?.tracks
    .find((t) => t.type === "caption")
    ?.cues?.find((cue) => currentTime >= cue.start && currentTime <= cue.end)?.text;

  const totalDuration = Math.max(1, timeline?.duration_seconds || 10);

  if (isLoading) {
    return (
      <div className="min-h-screen bg-[#08090d] flex items-center justify-center text-slate-400 gap-3">
        <div className="h-6 w-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
        <span className="text-sm font-medium">Loading OmniCut Studio workspace...</span>
      </div>
    );
  }

  return (
    <div className="h-screen w-screen bg-[#08090d] text-slate-100 flex flex-col overflow-hidden select-none">
      {/* Top Studio Bar */}
      <header className="h-14 border-b border-[#1c1f2e] bg-[#0d0f17] px-4 flex items-center justify-between shrink-0 z-30">
        <div className="flex items-center gap-3">
          <Link
            href="/"
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
            title="Back to Dashboard"
          >
            <ArrowLeft className="h-4 w-4" />
          </Link>
          
          <div className="flex items-center gap-2">
            <h2 className="font-bold text-sm text-white tracking-tight">
              {project?.title || "Untitled Project"}
            </h2>
            <span className="px-1.5 py-0.5 rounded text-[10px] font-mono font-bold bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
              {timeline?.canvas?.aspect_ratio || project?.aspect_ratio || "16:9"}
            </span>
          </div>

          {/* Undo / Redo Controls */}
          <div className="flex items-center gap-1 bg-[#121520] border border-[#202538] rounded-lg p-0.5 ml-2">
            <button
              onClick={() => undo()}
              disabled={!canUndo}
              className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-30 disabled:hover:bg-transparent transition-colors"
              title="Undo (Ctrl+Z)"
            >
              <Undo2 className="h-3.5 w-3.5" />
            </button>
            <button
              onClick={() => redo()}
              disabled={!canRedo}
              className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-30 disabled:hover:bg-transparent transition-colors"
              title="Redo (Ctrl+Y)"
            >
              <Redo2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* Center Timecode and Playback Transport */}
        <div className="flex items-center gap-4">
          <div className="flex items-center gap-1.5 px-3 py-1 bg-[#121520] border border-[#202538] rounded-lg font-mono text-xs text-indigo-300">
            <span className="text-white font-bold">{formatTimecode(currentTime)}</span>
            <span className="text-slate-600">/</span>
            <span className="text-slate-400">{formatTimecode(totalDuration)}</span>
          </div>

          <div className="flex items-center gap-1 bg-[#121520] border border-[#202538] rounded-lg p-0.5">
            <button
              onClick={() => setCurrentTime(Math.max(0, currentTime - 1))}
              className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
              title="Step backward 1s (Left Arrow)"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </button>
            <button
              onClick={() => setIsPlaying(!isPlaying)}
              className="px-3 py-1 rounded bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-xs flex items-center gap-1 transition-all"
              title="Play/Pause (Space)"
            >
              {isPlaying ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
              <span>{isPlaying ? "Pause" : "Play"}</span>
            </button>
            <button
              onClick={() => splitClipAtPlayhead()}
              className="p-1.5 rounded text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
              title="Split Clip at Playhead (S)"
            >
              <Scissors className="h-3.5 w-3.5" />
            </button>
            <button
              onClick={() => deleteSelectedClip()}
              disabled={!selectedClipId}
              className="p-1.5 rounded text-slate-400 hover:text-red-400 hover:bg-slate-800 disabled:opacity-30 transition-colors"
              title="Delete Selected Clip (Delete)"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* Right Actions: Zoom, Save, Export */}
        <div className="flex items-center gap-3">
          {/* Zoom Slider */}
          <div className="flex items-center gap-1.5 px-2 py-1 bg-[#121520] border border-[#202538] rounded-lg text-xs text-slate-400">
            <ZoomOut className="h-3.5 w-3.5 text-slate-500 cursor-pointer" onClick={() => setZoom(zoom - 15)} />
            <input
              type="range"
              min="20"
              max="200"
              value={zoom}
              onChange={(e) => setZoom(Number(e.target.value))}
              className="w-16 h-1 bg-slate-700 rounded-lg appearance-none cursor-pointer accent-indigo-500"
            />
            <ZoomIn className="h-3.5 w-3.5 text-slate-500 cursor-pointer" onClick={() => setZoom(zoom + 15)} />
          </div>

          <button
            onClick={handleSaveTimeline}
            disabled={isSaving}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border transition-all ${
              saveSuccess
                ? "bg-emerald-950/60 border-emerald-500/50 text-emerald-300"
                : isDirty
                ? "bg-amber-600/20 border-amber-500/50 text-amber-300 hover:bg-amber-600/30"
                : "bg-[#161926] border-[#252a3d] text-slate-300 hover:bg-slate-800"
            }`}
          >
            {saveSuccess ? (
              <>
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                <span>Saved</span>
              </>
            ) : (
              <>
                <Save className="h-3.5 w-3.5" />
                <span>{isSaving ? "Saving..." : isDirty ? "Save *" : "Save"}</span>
              </>
            )}
          </button>

          <Link
            href="/studio"
            className="flex items-center gap-1.5 px-3 py-1.5 border border-indigo-500/30 hover:border-indigo-400 bg-indigo-950/30 text-indigo-300 hover:text-white rounded-lg text-xs font-semibold transition-all"
            title="Open OmniCut AI Video Studio"
          >
            <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
            <span>AI Studio</span>
          </Link>

          <button
            onClick={handleTriggerExport}
            className="flex items-center gap-1.5 px-3.5 py-1.5 bg-gradient-to-r from-indigo-600 to-purple-600 hover:from-indigo-500 hover:to-purple-500 text-white rounded-lg text-xs font-bold shadow-md shadow-indigo-600/20 transition-all hover:scale-[1.02]"
          >
            <Download className="h-3.5 w-3.5" />
            <span>Export</span>
          </button>
        </div>
      </header>

      {/* Main Studio Workspace (Left Dock + Center Player + Right Tool Panel) */}
      <div className="flex-1 flex overflow-hidden">
        {/* Left Vertical Icon Dock */}
        <aside className="w-14 border-r border-[#1a1d2c] bg-[#0d0f17] flex flex-col items-center py-3 gap-2 shrink-0 z-20">
          {[
            { id: "media", icon: FileVideo, label: "Media" },
            { id: "trim", icon: Sliders, label: "Trim & Audio" },
            { id: "silence", icon: VolumeX, label: "Silence" },
            { id: "captions", icon: Subtitles, label: "Captions" },
            { id: "ai", icon: Sparkles, label: "AI Prompt" },
            { id: "format", icon: Crop, label: "Canvas" },
          ].map((item) => {
            const Icon = item.icon;
            const isActive = activeTool === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setActiveTool(item.id as any)}
                className={`p-2.5 rounded-xl transition-all relative group ${
                  isActive
                    ? "bg-indigo-600 text-white shadow-lg shadow-indigo-600/30"
                    : "text-slate-400 hover:text-white hover:bg-slate-800/60"
                }`}
                title={item.label}
              >
                <Icon className="h-5 w-5" />
                <span className="absolute left-16 bg-[#161926] text-white text-[10px] font-semibold px-2 py-1 rounded shadow-lg border border-slate-700 pointer-events-none opacity-0 group-hover:opacity-100 transition-opacity whitespace-nowrap z-50">
                  {item.label}
                </span>
              </button>
            );
          })}
        </aside>

        {/* Left Side Tool Drawer */}
        <div className="w-80 border-r border-[#1a1d2c] bg-[#0f111a] flex flex-col shrink-0 overflow-y-auto">
          {/* Media Tab */}
          {activeTool === "media" && (
            <div className="p-4 flex flex-col h-full">
              <div className="flex items-center justify-between mb-3">
                <h3 className="font-bold text-xs uppercase tracking-wider text-slate-300">
                  Project Assets
                </h3>
                <button
                  onClick={() => setShowUploadModal(true)}
                  className="flex items-center gap-1 px-2.5 py-1 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-semibold shadow transition-all"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Upload</span>
                </button>
              </div>

              <div className="flex-1 space-y-2 overflow-y-auto pr-1">
                {assets.length === 0 ? (
                  <div className="border border-dashed border-slate-800 rounded-xl p-6 text-center text-slate-500">
                    <FileVideo className="h-8 w-8 mx-auto mb-2 text-slate-600" />
                    <p className="text-xs">No media uploaded yet.</p>
                  </div>
                ) : (
                  assets.map((asset) => (
                    <div
                      key={asset.id}
                      className="p-3 rounded-xl bg-[#141724] border border-[#202538] hover:border-indigo-500/50 transition-all flex flex-col gap-2 group"
                    >
                      <div className="flex items-start justify-between">
                        <div className="flex items-center gap-2">
                          <div className="h-8 w-8 rounded-lg bg-indigo-950/60 border border-indigo-500/30 flex items-center justify-center text-indigo-400 overflow-hidden">
                            {asset.thumbnail_url ? (
                              <img src={asset.thumbnail_url} alt="" className="w-full h-full object-cover" />
                            ) : (
                              <Film className="h-4 w-4" />
                            )}
                          </div>
                          <div className="max-w-[140px]">
                            <p className="font-bold text-xs text-white truncate" title={asset.file_name}>
                              {asset.file_name}
                            </p>
                            <p className="text-[10px] text-slate-400 font-mono">
                              {asset.duration_seconds ? `${asset.duration_seconds.toFixed(1)}s` : "Processing..."}
                            </p>
                          </div>
                        </div>

                        <div className="flex items-center gap-1">
                          {selectedClip && (
                            <button
                              onClick={() => {
                                assignAssetToClip(selectedClip.id, asset);
                                setToastMessage(`Assigned ${asset.file_name} to selected clip!`);
                              }}
                              className="px-2 py-1 rounded bg-emerald-600/20 hover:bg-emerald-600 text-emerald-300 hover:text-white text-[10px] font-bold border border-emerald-500/30 transition-all"
                              title="Assign this media asset to replace selected clip/slot"
                            >
                              Assign
                            </button>
                          )}
                          <button
                            onClick={() => {
                              addClipToTrack(asset, "video");
                              setActiveTool("trim");
                            }}
                            className="px-2 py-1 rounded bg-indigo-600/20 hover:bg-indigo-600 text-indigo-300 hover:text-white text-[10px] font-bold border border-indigo-500/30 transition-all"
                            title="Add to timeline"
                          >
                            + Timeline
                          </button>
                        </div>
                      </div>

                      {/* Waveform Micro-Preview */}
                      {asset.waveform_data?.peaks && (
                        <div className="h-5 w-full bg-slate-900/60 rounded flex items-center px-1 gap-0.5 overflow-hidden">
                          {asset.waveform_data.peaks.slice(0, 32).map((p, idx) => (
                            <div
                              key={idx}
                              className="w-1 bg-emerald-500/80 rounded-full"
                              style={{ height: `${Math.max(15, p * 100)}%` }}
                            />
                          ))}
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          )}

          {/* Clip Trim & Audio Inspector Tab */}
          {activeTool === "trim" && (
            <div className="p-4 flex flex-col h-full space-y-4">
              <div>
                <h3 className="font-bold text-xs uppercase tracking-wider text-slate-300 mb-1">
                  Clip Trim & Audio
                </h3>
                <p className="text-xs text-slate-400">
                  Non-destructive trim boundaries and audio controls for selected clip.
                </p>
              </div>

              {selectedClip ? (
                <div className="space-y-4">
                  {/* Clip Info Card */}
                  <div className="p-3 bg-[#141724] border border-[#202538] rounded-xl flex items-center gap-3">
                    <div className="h-10 w-10 rounded-lg bg-indigo-950/60 border border-indigo-500/30 flex items-center justify-center text-indigo-400 shrink-0 overflow-hidden">
                      {selectedClipAsset?.thumbnail_url ? (
                        <img src={selectedClipAsset.thumbnail_url} alt="" className="w-full h-full object-cover" />
                      ) : (
                        <Film className="h-5 w-5" />
                      )}
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="font-bold text-xs text-white truncate">{selectedClip.name || selectedClip.id}</p>
                      <p className="text-[10px] text-slate-400 font-mono">
                        Clip Length: {(selectedClip.timeline_out - selectedClip.timeline_in).toFixed(2)}s
                        {selectedClipAsset?.duration_seconds && ` / Source: ${selectedClipAsset.duration_seconds.toFixed(1)}s`}
                      </p>
                    </div>
                  </div>

                  {/* Media Assignment / Swap for Selected Clip */}
                  <div className="p-3 bg-[#121522] border border-[#202538] rounded-xl space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-200">Assigned Asset</span>
                      {selectedClipAsset ? (
                        <span className="text-[10px] text-emerald-400 bg-emerald-500/10 px-2 py-0.5 rounded-full border border-emerald-500/20 font-medium">Ready</span>
                      ) : (
                        <span className="text-[10px] text-amber-400 bg-amber-500/10 px-2 py-0.5 rounded-full border border-amber-500/20 font-medium">Template Slot</span>
                      )}
                    </div>
                    <select
                      value={selectedClip.asset_id || ""}
                      onChange={(e) => {
                        const sel = assets.find((a) => a.id === e.target.value);
                        if (sel) {
                          assignAssetToClip(selectedClip.id, sel);
                          setToastMessage(`Assigned ${sel.file_name} to selected clip!`);
                        }
                      }}
                      className="w-full bg-[#181c2e] border border-slate-700 hover:border-slate-600 rounded-lg px-2.5 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-indigo-500"
                    >
                      <option value="" disabled>Choose media to link to this clip...</option>
                      {assets.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.file_name} {a.duration_seconds ? `(${Math.round(a.duration_seconds)}s)` : "(Image)"}
                        </option>
                      ))}
                    </select>
                  </div>

                  {/* Trim In (Start Cut) */}
                  <div className="space-y-1.5">
                    <label className="text-xs font-semibold text-slate-300 flex justify-between">
                      <span>Trim Start (Cut In)</span>
                      <span className="font-mono text-indigo-400">{selectedClip.source_in.toFixed(2)}s</span>
                    </label>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => {
                          const res = trimClip(selectedClip.id, Math.max(0, selectedClip.source_in - 0.5), selectedClip.source_out);
                          if (!res.success && res.error) setToastMessage(res.error);
                        }}
                        className="px-2 py-1 bg-[#1a1d2e] hover:bg-slate-700 text-xs font-mono rounded text-slate-300"
                      >
                        -0.5s
                      </button>
                      <input
                        type="number"
                        step="0.1"
                        min="0"
                        max={selectedClip.source_out - 0.1}
                        value={selectedClip.source_in}
                        onChange={(e) => {
                          const val = parseFloat(e.target.value) || 0;
                          const res = trimClip(selectedClip.id, val, selectedClip.source_out);
                          if (!res.success && res.error) setToastMessage(res.error);
                        }}
                        className="flex-1 bg-[#121522] border border-[#23283c] rounded-lg px-2.5 py-1 text-xs font-mono text-white focus:outline-none focus:border-indigo-500"
                      />
                      <button
                        onClick={() => {
                          const res = trimClip(selectedClip.id, Math.min(selectedClip.source_out - 0.1, selectedClip.source_in + 0.5), selectedClip.source_out);
                          if (!res.success && res.error) setToastMessage(res.error);
                        }}
                        className="px-2 py-1 bg-[#1a1d2e] hover:bg-slate-700 text-xs font-mono rounded text-slate-300"
                      >
                        +0.5s
                      </button>
                    </div>
                    <button
                      onClick={() => {
                        const relTime = selectedClip.source_in + (currentTime - selectedClip.timeline_in) * selectedClip.speed;
                        if (relTime < selectedClip.source_out) {
                          const res = trimClip(selectedClip.id, Math.max(0, relTime), selectedClip.source_out);
                          if (!res.success && res.error) setToastMessage(res.error);
                        } else {
                          setToastMessage("Playhead is past current end trim point");
                        }
                      }}
                      className="w-full py-1 text-[11px] font-semibold bg-indigo-950/40 hover:bg-indigo-900/60 border border-indigo-500/20 text-indigo-300 rounded-lg transition-all"
                    >
                      Snap Start to Playhead ({currentTime.toFixed(2)}s)
                    </button>
                  </div>

                  {/* Trim Out (End Cut) */}
                  <div className="space-y-1.5">
                    <label className="text-xs font-semibold text-slate-300 flex justify-between">
                      <span>Trim End (Cut Out)</span>
                      <span className="font-mono text-indigo-400">{selectedClip.source_out.toFixed(2)}s</span>
                    </label>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => {
                          const res = trimClip(selectedClip.id, selectedClip.source_in, Math.max(selectedClip.source_in + 0.1, selectedClip.source_out - 0.5));
                          if (!res.success && res.error) setToastMessage(res.error);
                        }}
                        className="px-2 py-1 bg-[#1a1d2e] hover:bg-slate-700 text-xs font-mono rounded text-slate-300"
                      >
                        -0.5s
                      </button>
                      <input
                        type="number"
                        step="0.1"
                        min={selectedClip.source_in + 0.1}
                        value={selectedClip.source_out}
                        onChange={(e) => {
                          const val = parseFloat(e.target.value) || (selectedClip.source_in + 1.0);
                          const res = trimClip(selectedClip.id, selectedClip.source_in, val);
                          if (!res.success && res.error) setToastMessage(res.error);
                        }}
                        className="flex-1 bg-[#121522] border border-[#23283c] rounded-lg px-2.5 py-1 text-xs font-mono text-white focus:outline-none focus:border-indigo-500"
                      />
                      <button
                        onClick={() => {
                          const maxAllowed = selectedClipAsset?.duration_seconds || (selectedClip.source_out + 10);
                          const res = trimClip(selectedClip.id, selectedClip.source_in, Math.min(maxAllowed, selectedClip.source_out + 0.5));
                          if (!res.success && res.error) setToastMessage(res.error);
                        }}
                        className="px-2 py-1 bg-[#1a1d2e] hover:bg-slate-700 text-xs font-mono rounded text-slate-300"
                      >
                        +0.5s
                      </button>
                    </div>
                    <button
                      onClick={() => {
                        const relTime = selectedClip.source_in + (currentTime - selectedClip.timeline_in) * selectedClip.speed;
                        if (relTime > selectedClip.source_in) {
                          const res = trimClip(selectedClip.id, selectedClip.source_in, relTime);
                          if (!res.success && res.error) setToastMessage(res.error);
                        } else {
                          setToastMessage("Playhead is before current start trim point");
                        }
                      }}
                      className="w-full py-1 text-[11px] font-semibold bg-indigo-950/40 hover:bg-indigo-900/60 border border-indigo-500/20 text-indigo-300 rounded-lg transition-all"
                    >
                      Snap End to Playhead ({currentTime.toFixed(2)}s)
                    </button>
                  </div>

                  {/* Audio Controls */}
                  <div className="p-3 bg-[#141724] border border-[#202538] rounded-xl space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-slate-200">Clip Audio</span>
                      <button
                        onClick={() => toggleClipMute(selectedClip.id)}
                        className={`flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-bold transition-all ${
                          selectedClip.volume === 0
                            ? "bg-red-600/20 text-red-400 border border-red-500/30"
                            : "bg-emerald-600/20 text-emerald-400 border border-emerald-500/30"
                        }`}
                      >
                        {selectedClip.volume === 0 ? <VolumeX className="h-3.5 w-3.5" /> : <Volume2 className="h-3.5 w-3.5" />}
                        <span>{selectedClip.volume === 0 ? "Muted" : "Active"}</span>
                      </button>
                    </div>

                    <div className="space-y-1">
                      <div className="flex justify-between text-[11px] text-slate-400">
                        <span>Volume</span>
                        <span className="font-mono">{Math.round((selectedClip.volume ?? 1.0) * 100)}%</span>
                      </div>
                      <input
                        type="range"
                        min="0"
                        max="2"
                        step="0.05"
                        value={selectedClip.volume ?? 1.0}
                        onChange={(e) => setClipVolume(selectedClip.id, parseFloat(e.target.value))}
                        className="w-full h-1.5 bg-slate-800 rounded-lg appearance-none cursor-pointer accent-indigo-500"
                      />
                    </div>
                  </div>

                  {/* Reset to Full Source */}
                  <button
                    onClick={() => {
                      resetClipTrim(selectedClip.id);
                      setToastMessage("Reset clip to original full duration");
                    }}
                    className="w-full py-2 border border-slate-700 hover:border-slate-500 text-slate-400 hover:text-white rounded-xl text-xs font-semibold transition-all flex items-center justify-center gap-1.5"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    <span>Reset to Full Source</span>
                  </button>
                </div>
              ) : (
                <div className="border border-dashed border-slate-800 rounded-xl p-8 text-center text-slate-500">
                  <Scissors className="h-8 w-8 mx-auto mb-2 text-slate-600" />
                  <p className="text-xs font-semibold text-slate-400 mb-1">No Clip Selected</p>
                  <p className="text-[11px] text-slate-500">
                    Click any clip on the timeline tracks below to adjust trim boundaries or toggle mute.
                  </p>
                </div>
              )}
            </div>
          )}

          {/* AI Prompt Tab */}
          {activeTool === "ai" && (
            <div className="p-4 flex flex-col h-full space-y-4 overflow-y-auto">
              <div>
                <h3 className="font-bold text-xs uppercase tracking-wider text-slate-300 mb-1">
                  AI Creative Assistant
                </h3>
                <p className="text-xs text-slate-400">
                  Natural language editing instruction engine for fast pacing, highlights, reframing, and audio.
                </p>
              </div>

              {/* Clarification prompt or normal prompt */}
              <div className="space-y-1.5">
                <label className="text-[11px] font-semibold text-slate-300 flex justify-between">
                  <span>{proposedPlan ? "Follow-up / Refine Instruction" : "Editing Instruction"}</span>
                  {proposedPlan && (
                    <button
                      onClick={() => {
                        setProposedPlan(null);
                        setAiPrompt("");
                      }}
                      className="text-[10px] text-slate-400 hover:text-indigo-400"
                    >
                      Clear Plan
                    </button>
                  )}
                </label>
                <textarea
                  value={aiPrompt}
                  onChange={(e) => setAiPrompt(e.target.value)}
                  placeholder={
                    proposedPlan?.needs_clarification
                      ? "Answer the clarification question above..."
                      : "e.g. 'Remove the first 10 seconds', 'Create a 30-second highlight', 'Mute original audio', or 'Resize this video to 9:16'"
                  }
                  className="w-full h-24 bg-[#121522] border border-[#23283c] rounded-xl p-3 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 resize-none transition-all"
                />
              </div>

              <div className="flex gap-2">
                <button
                  onClick={() => handleGenerateAiPlan(Boolean(proposedPlan))}
                  disabled={isAiThinking || !aiPrompt.trim()}
                  className="flex-1 py-2.5 bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 disabled:opacity-50 text-white rounded-xl text-xs font-bold shadow-md transition-all flex items-center justify-center gap-1.5"
                >
                  <Sparkles className="h-4 w-4" />
                  <span>
                    {isAiThinking
                      ? "Analyzing..."
                      : proposedPlan
                      ? "Update / Refine Plan"
                      : "Compile Edit Plan"}
                  </span>
                </button>
              </div>

              {proposedPlan && (
                <div className="bg-[#121522] border border-indigo-500/40 rounded-xl p-3 space-y-3 animate-in fade-in">
                  {/* Status header */}
                  <div className="flex items-center justify-between text-xs font-bold">
                    <div className="flex items-center gap-1.5 text-indigo-400">
                      <CheckCircle2 className="h-4 w-4" />
                      <span>{proposedPlan.needs_clarification ? "Clarification Requested" : "Proposed Edit Plan"}</span>
                    </div>
                    {proposedPlan.estimated_duration_delta !== 0 && (
                      <span className="text-[10px] font-mono text-slate-400">
                        Δ {proposedPlan.estimated_duration_delta > 0 ? "+" : ""}
                        {proposedPlan.estimated_duration_delta.toFixed(1)}s
                      </span>
                    )}
                  </div>

                  {/* Clarification Box */}
                  {proposedPlan.needs_clarification && proposedPlan.clarification_question && (
                    <div className="p-2.5 bg-amber-500/10 border border-amber-500/30 rounded-lg space-y-1">
                      <div className="flex items-center gap-1.5 text-amber-400 text-xs font-semibold">
                        <AlertCircle className="h-3.5 w-3.5" />
                        <span>Ambiguous Instruction</span>
                      </div>
                      <p className="text-[11px] text-amber-200/90 leading-relaxed">
                        {proposedPlan.clarification_question}
                      </p>
                    </div>
                  )}

                  {/* Validation Warnings */}
                  {proposedPlan.validation_warnings && proposedPlan.validation_warnings.length > 0 && (
                    <div className="p-2 bg-yellow-500/10 border border-yellow-500/30 rounded-lg space-y-1">
                      <div className="flex items-center gap-1 text-yellow-400 text-[11px] font-semibold">
                        <AlertCircle className="h-3 w-3" />
                        <span>Validation Notes</span>
                      </div>
                      {proposedPlan.validation_warnings.map((w, idx) => (
                        <p key={idx} className="text-[10px] text-yellow-200/80">
                          • {w}
                        </p>
                      ))}
                    </div>
                  )}

                  {/* Summary */}
                  <p className="text-[11px] text-slate-300 leading-relaxed">{proposedPlan.summary}</p>

                  {/* Action list */}
                  {proposedPlan.actions.length > 0 && (
                    <div className="space-y-1.5 pt-1 border-t border-slate-800">
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                        Actions ({proposedPlan.actions.length}):
                      </div>
                      <div className="space-y-1 max-h-40 overflow-y-auto pr-1">
                        {proposedPlan.actions.map((act, idx) => (
                          <div
                            key={idx}
                            className="p-1.5 bg-[#181c2d] border border-slate-800 rounded text-[11px] flex items-start gap-2"
                          >
                            <span className="px-1 py-0.5 bg-indigo-900/50 text-indigo-300 font-mono text-[9px] rounded uppercase shrink-0">
                              {act.action_type}
                            </span>
                            <span className="text-slate-300 leading-tight">{act.description}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Action buttons */}
                  <div className="flex items-center gap-2 pt-2 border-t border-slate-800">
                    <button
                      onClick={handleRejectAiPlan}
                      disabled={isAiThinking}
                      className="flex-1 py-1.5 rounded-lg border border-slate-700 text-xs text-slate-400 hover:text-white transition-colors"
                    >
                      Reject
                    </button>
                    <button
                      onClick={handleApplyAiPlan}
                      disabled={isAiThinking || proposedPlan.needs_clarification}
                      className="flex-1 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-bold transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      {isAiThinking
                        ? "Applying..."
                        : proposedPlan.needs_clarification
                        ? "Clarification Needed"
                        : "Approve & Apply"}
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Canvas Format Tab */}
          {activeTool === "format" && (
            <div className="p-4 flex flex-col h-full space-y-4">
              <div>
                <h3 className="font-bold text-xs uppercase tracking-wider text-slate-300 mb-1">
                  Social Media Presets
                </h3>
                <p className="text-xs text-slate-400">
                  Non-destructively reframe your canvas for social media feeds without re-encoding media.
                </p>
              </div>

              <div className="space-y-2">
                {[
                  { id: "16:9", label: "16:9 Widescreen (1920x1080)", badge: "YouTube" },
                  { id: "9:16", label: "9:16 Vertical (1080x1920)", badge: "TikTok / Reels / Shorts" },
                  { id: "1:1", label: "1:1 Square (1080x1080)", badge: "Instagram Grid" },
                  { id: "4:5", label: "4:5 Portrait (1080x1350)", badge: "Instagram Feed" },
                ].map((item) => (
                  <button
                    key={item.id}
                    onClick={() => handleApplyFormatPreset(item.id)}
                    className={`w-full p-3 rounded-xl border text-xs font-bold text-left transition-all ${
                      (timeline?.canvas?.aspect_ratio || project?.aspect_ratio) === item.id
                        ? "bg-indigo-600/20 border-indigo-500 text-white shadow-md shadow-indigo-500/10"
                        : "bg-[#131622] border-slate-800 text-slate-400 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-0.5">
                      <span className="text-white">{item.label}</span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-indigo-400 font-normal">
                        {item.badge}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Center Video Monitor Preview Canvas */}
        <div className="flex-1 bg-[#090a10] flex flex-col items-center justify-center p-6 relative overflow-hidden">
          {/* Aspect-Ratio Video Container */}
          <div
            className={`relative rounded-xl border border-[#23283c] bg-black shadow-2xl flex items-center justify-center overflow-hidden transition-all duration-300 ${
              (timeline?.canvas?.aspect_ratio || project?.aspect_ratio) === "9:16"
                ? "h-[90%] aspect-[9/16]"
                : (timeline?.canvas?.aspect_ratio || project?.aspect_ratio) === "1:1"
                ? "h-[85%] aspect-square"
                : (timeline?.canvas?.aspect_ratio || project?.aspect_ratio) === "4:5"
                ? "h-[88%] aspect-[4/5]"
                : "w-[85%] aspect-video"
            }`}
          >
            {/* Playback Error Overlay */}
            {mediaError ? (
              <div className="absolute inset-0 bg-slate-950/90 flex flex-col items-center justify-center p-6 text-center z-20">
                <AlertCircle className="h-10 w-10 text-amber-400 mb-2" />
                <p className="text-sm font-bold text-white mb-1">Preview Playback Failed</p>
                <p className="text-xs text-slate-400 max-w-sm mb-4">{mediaError}</p>
                <button
                  onClick={() => {
                    setMediaError(null);
                    if (videoRef.current) {
                      videoRef.current.load();
                    }
                  }}
                  className="px-3.5 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  <span>Retry Video</span>
                </button>
              </div>
            ) : null}

            {/* Video / Media Player */}
            {activeAsset?.id ? (
              isImageAsset(activeAsset) ? (
                <img
                  src={getAssetMediaUrl(activeAsset)}
                  alt={activeAsset.file_name}
                  className="w-full h-full object-contain select-none"
                />
              ) : (
                <video
                  ref={videoRef}
                  src={getAssetMediaUrl(activeAsset)}
                  className="w-full h-full object-contain"
                  playsInline
                  onError={() => {
                    setMediaError(`Failed to decode media asset "${activeAsset.file_name}". Ensure proxy exists.`);
                  }}
                  onTimeUpdate={(e) => {
                    if (activeClip) {
                      const videoCurrent = e.currentTarget.currentTime;
                      const calculatedTl = activeClip.timeline_in + (videoCurrent - activeClip.source_in) / (activeClip.speed || 1.0);
                      if (!isPlaying) {
                        setCurrentTime(Math.max(0, calculatedTl));
                      }
                    }
                  }}
                />
              )
            ) : activeClip ? (
              /* Template Slot Placeholder */
              <div className="absolute inset-0 bg-gradient-to-br from-slate-900 via-indigo-950/40 to-slate-950 flex flex-col items-center justify-center p-6 text-center z-10">
                <div className="h-12 w-12 rounded-2xl bg-indigo-600/20 border border-indigo-500/40 flex items-center justify-center text-indigo-400 mb-3 shadow-lg shadow-indigo-500/10">
                  <Film className="h-6 w-6" />
                </div>
                <span className="px-2.5 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 mb-2">
                  Template Media Slot
                </span>
                <p className="text-sm font-bold text-white mb-1">
                  {activeClip.name || activeClip.id}
                </p>
                <p className="text-xs text-slate-400 max-w-xs mb-4">
                  This template slot is waiting for media. Assign an uploaded video or image to preview it.
                </p>
                {assets.length > 0 ? (
                  <select
                    onChange={(e) => {
                      const sel = assets.find((a) => a.id === e.target.value);
                      if (sel) {
                        assignAssetToClip(activeClip.id, sel);
                        setToastMessage(`Assigned ${sel.file_name} to slot!`);
                      }
                    }}
                    defaultValue=""
                    className="px-3 py-1.5 bg-[#141724] border border-indigo-500/40 hover:border-indigo-400 rounded-xl text-xs text-white focus:outline-none"
                  >
                    <option value="" disabled>Choose Project Asset...</option>
                    {assets.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.file_name} {a.duration_seconds ? `(${Math.round(a.duration_seconds)}s)` : "(Image)"}
                      </option>
                    ))}
                  </select>
                ) : (
                  <button
                    onClick={() => setShowUploadModal(true)}
                    className="px-3.5 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-semibold flex items-center gap-1.5 transition-all shadow-md shadow-indigo-600/20"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>Upload Media to Project</span>
                  </button>
                )}
              </div>
            ) : (
              <div className="absolute inset-0 bg-gradient-to-br from-slate-900 via-indigo-950/20 to-black flex items-center justify-center">
                <Film className="h-16 w-16 text-indigo-500/20 animate-pulse" />
              </div>
            )}

            {/* Live Subtitle Overlay */}
            {currentCaption && (
              <div className="absolute bottom-10 inset-x-4 flex justify-center pointer-events-none z-10 animate-in fade-in zoom-in-95 duration-150">
                <span className="bg-black/85 backdrop-blur-md text-amber-300 font-extrabold text-sm md:text-base px-4 py-1.5 rounded-lg border border-amber-400/40 text-center shadow-2xl tracking-wide uppercase drop-shadow-[0_2px_10px_rgba(255,215,0,0.3)]">
                  {currentCaption}
                </span>
              </div>
            )}

            {/* Playhead Time Badge */}
            <div className="absolute top-3 left-3 px-2 py-1 bg-black/60 backdrop-blur-md rounded text-[10px] font-mono text-slate-400 border border-white/10 z-10 flex items-center gap-2">
              <span>{formatTimecode(currentTime)}</span>
              {videoTrack?.muted && (
                <span className="text-red-400 flex items-center gap-0.5">
                  <VolumeX className="h-3 w-3" />
                  Muted
                </span>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Bottom Multitrack Timeline Component */}
      <div className="h-64 border-t border-[#1a1d2c] bg-[#0c0e17] flex flex-col shrink-0 z-20">
        {/* Timeline Header Ruler */}
        <div className="h-8 border-b border-[#1c1f2e] bg-[#0f111a] flex items-center relative overflow-hidden px-4">
          <div className="w-40 shrink-0 font-bold text-[10px] uppercase tracking-wider text-slate-500">
            Timeline Tracks
          </div>

          <div
            ref={timelineContainerRef}
            className="flex-1 h-full relative overflow-x-hidden"
          >
            {/* Second markers */}
            {Array.from({ length: Math.ceil(totalDuration) + 5 }).map((_, i) => (
              <div
                key={i}
                className="absolute top-0 bottom-0 border-l border-slate-800 text-[9px] font-mono text-slate-600 pl-1 pt-0.5 select-none"
                style={{ left: `${i * zoom}px` }}
              >
                {i % 2 === 0 ? `${i}s` : ""}
              </div>
            ))}

            {/* Draggable Red Playhead Head */}
            <div
              className="absolute top-0 bottom-0 w-0.5 bg-red-500 z-40 pointer-events-none"
              style={{ left: `${currentTime * zoom}px` }}
            >
              <div className="w-3 h-3 bg-red-500 -ml-1.5 rotate-45 rounded-sm shadow-md" />
            </div>
          </div>
        </div>

        {/* Tracks List */}
        <div className="flex-1 overflow-y-auto overflow-x-hidden">
          {timeline?.tracks.map((track) => (
            <div
              key={track.id}
              className="h-16 border-b border-[#181a28] flex items-center relative group"
            >
              {/* Track Left Info Header with Mute Toggle */}
              <div className="w-40 shrink-0 h-full border-r border-[#1a1d2c] bg-[#0e101b] px-3 flex items-center justify-between z-10">
                <div className="flex flex-col min-w-0">
                  <span className="font-semibold text-xs text-slate-300 truncate">
                    {track.name}
                  </span>
                  <span className="text-[10px] font-mono uppercase text-slate-500">
                    {track.type}
                  </span>
                </div>
                <button
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleTrackMute(track.id);
                  }}
                  className={`p-1 rounded transition-colors ${
                    track.muted
                      ? "text-red-400 bg-red-950/50 border border-red-500/30"
                      : "text-slate-500 hover:text-white hover:bg-slate-800"
                  }`}
                  title={track.muted ? "Unmute Track" : "Mute Track"}
                >
                  {track.muted ? <VolumeX className="h-3.5 w-3.5" /> : <Volume2 className="h-3.5 w-3.5" />}
                </button>
              </div>

              {/* Track Content Timeline Lane */}
              <div
                className="flex-1 h-full relative bg-[#090b13] cursor-pointer"
                onClick={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect();
                  const clickX = e.clientX - rect.left;
                  const newTime = Math.max(0, clickX / zoom);
                  setCurrentTime(newTime);
                }}
              >
                {/* Video / Audio Clips */}
                {track.clips.map((clip) => {
                  const left = clip.timeline_in * zoom;
                  const width = Math.max(12, (clip.timeline_out - clip.timeline_in) * zoom);
                  const isSelected = selectedClipId === clip.id;

                  return (
                    <div
                      key={clip.id}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelectedClipId(clip.id);
                        setActiveTool("trim");
                      }}
                      className={`absolute top-1.5 bottom-1.5 rounded-lg border px-2 flex flex-col justify-center overflow-hidden transition-all group/clip ${
                        isSelected
                          ? "bg-indigo-600/90 border-white text-white shadow-lg shadow-indigo-600/30 z-20"
                          : track.type === "video"
                          ? "bg-indigo-950/80 border-indigo-500/40 text-indigo-200 hover:border-indigo-400"
                          : "bg-emerald-950/80 border-emerald-500/40 text-emerald-200 hover:border-emerald-400"
                      }`}
                      style={{ left: `${left}px`, width: `${width}px` }}
                    >
                      {/* Left Trim Handle */}
                      <div
                        className="absolute left-0 top-0 bottom-0 w-2.5 bg-indigo-400/30 hover:bg-white cursor-ew-resize opacity-0 group-hover/clip:opacity-100 z-30 transition-opacity flex items-center justify-center"
                        title="Drag to trim start cut"
                        onMouseDown={(e) => {
                          e.stopPropagation();
                          const startX = e.clientX;
                          const initialSourceIn = clip.source_in;
                          const initialTimelineIn = clip.timeline_in;

                          const onMouseMove = (moveEvt: MouseEvent) => {
                            const deltaX = moveEvt.clientX - startX;
                            const deltaTime = deltaX / zoom;
                            const newSourceIn = Math.max(0, initialSourceIn + deltaTime);
                            if (newSourceIn < clip.source_out - 0.2) {
                              trimClip(clip.id, newSourceIn, clip.source_out, Math.max(0, initialTimelineIn + deltaTime));
                            }
                          };

                          const onMouseUp = () => {
                            window.removeEventListener("mousemove", onMouseMove);
                            window.removeEventListener("mouseup", onMouseUp);
                          };

                          window.addEventListener("mousemove", onMouseMove);
                          window.addEventListener("mouseup", onMouseUp);
                        }}
                      >
                        <div className="w-0.5 h-3 bg-white/90 rounded-full" />
                      </div>

                      <div className="flex items-center justify-between pointer-events-none px-1">
                        <span className="font-bold text-[11px] truncate">
                          {clip.name || `Clip (${(clip.timeline_out - clip.timeline_in).toFixed(1)}s)`}
                        </span>
                        {clip.volume === 0 && (
                          <VolumeX className="h-3 w-3 text-red-400 shrink-0 ml-1" />
                        )}
                      </div>
                      <span className="text-[9px] opacity-75 font-mono pointer-events-none px-1">
                        [{clip.source_in.toFixed(1)}s - {clip.source_out.toFixed(1)}s] • {(clip.timeline_out - clip.timeline_in).toFixed(2)}s
                      </span>

                      {/* Right Trim Handle */}
                      <div
                        className="absolute right-0 top-0 bottom-0 w-2.5 bg-indigo-400/30 hover:bg-white cursor-ew-resize opacity-0 group-hover/clip:opacity-100 z-30 transition-opacity flex items-center justify-center"
                        title="Drag to trim end cut"
                        onMouseDown={(e) => {
                          e.stopPropagation();
                          const startX = e.clientX;
                          const initialSourceOut = clip.source_out;

                          const onMouseMove = (moveEvt: MouseEvent) => {
                            const deltaX = moveEvt.clientX - startX;
                            const deltaTime = deltaX / zoom;
                            const newSourceOut = Math.max(clip.source_in + 0.2, initialSourceOut + deltaTime);
                            trimClip(clip.id, clip.source_in, newSourceOut);
                          };

                          const onMouseUp = () => {
                            window.removeEventListener("mousemove", onMouseMove);
                            window.removeEventListener("mouseup", onMouseUp);
                          };

                          window.addEventListener("mousemove", onMouseMove);
                          window.addEventListener("mouseup", onMouseUp);
                        }}
                      >
                        <div className="w-0.5 h-3 bg-white/90 rounded-full" />
                      </div>
                    </div>
                  );
                })}

                {/* Subtitle Cue Pills (Caption Track) */}
                {track.type === "caption" &&
                  track.cues?.map((cue) => {
                    const left = cue.start * zoom;
                    const width = (cue.end - cue.start) * zoom;

                    return (
                      <div
                        key={cue.id}
                        className="absolute top-2 bottom-2 rounded-md bg-amber-950/70 border border-amber-500/40 text-amber-200 px-2 flex items-center overflow-hidden text-[10px] font-semibold truncate"
                        style={{ left: `${left}px`, width: `${width}px` }}
                        title={cue.text}
                      >
                        {cue.text}
                      </div>
                    );
                  })}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Resumable Chunked Uploader Modal */}
      {showUploadModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#11131c] border border-slate-800 rounded-2xl max-w-md w-full p-6 shadow-2xl relative">
            <h3 className="text-lg font-bold text-white mb-1">Upload Media Asset</h3>
            <p className="text-xs text-slate-400 mb-5">
              Direct-to-storage stream. Validates codecs, generates 720p proxies, and creates waveforms automatically.
            </p>

            {isUploading ? (
              <div className="space-y-4 py-4">
                <div className="flex justify-between text-xs text-slate-300 font-semibold">
                  <span>{uploadStatusText}</span>
                  <span className="font-mono text-indigo-400">{uploadProgress}%</span>
                </div>
                <div className="w-full h-2 bg-slate-800 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-gradient-to-r from-indigo-500 to-purple-500 transition-all duration-300"
                    style={{ width: `${uploadProgress}%` }}
                  />
                </div>
              </div>
            ) : (
              <div>
                <label className="border-2 border-dashed border-slate-700 hover:border-indigo-500 rounded-xl p-8 flex flex-col items-center justify-center cursor-pointer bg-slate-900/50 hover:bg-indigo-950/10 transition-all block text-center">
                  <UploadCloud className="h-10 w-10 text-indigo-400 mb-2" />
                  <span className="text-xs font-bold text-white block mb-1">
                    Click to select video or drag & drop
                  </span>
                  <span className="text-[10px] text-slate-500">
                    MP4, MOV, WEBM (Resumable up to 2GB)
                  </span>
                  <input
                    type="file"
                    accept="video/*"
                    className="hidden"
                    onChange={(e) => {
                      if (e.target.files?.[0]) {
                        handleFileUpload(e.target.files[0]);
                      }
                    }}
                  />
                </label>

                <div className="flex justify-end mt-4">
                  <button
                    onClick={() => setShowUploadModal(false)}
                    className="px-4 py-2 text-xs font-semibold text-slate-400 hover:text-white"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Export Render Modal */}
      {showExportModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-[#11131c] border border-slate-800 rounded-2xl max-w-lg w-full p-6 shadow-2xl relative max-h-[90vh] overflow-y-auto">
            <h3 className="text-lg font-bold text-white mb-1">Export Finished Video</h3>
            <p className="text-xs text-slate-400 mb-4">
              Rendering non-destructive timeline clips, transitions, and audio mix into a master MP4.
            </p>

            {isExporting ? (
              <div className="py-8 flex flex-col items-center justify-center gap-4">
                <div className="relative flex items-center justify-center">
                  <div className="h-14 w-14 border-4 border-indigo-500/20 border-t-indigo-500 rounded-full animate-spin" />
                  <span className="absolute font-mono text-xs font-bold text-white">{renderProgress}%</span>
                </div>
                <div className="w-full space-y-2">
                  <div className="flex justify-between text-xs text-slate-300">
                    <span className="font-semibold">{renderStage || "Processing video..."}</span>
                    <span className="font-mono text-indigo-400">{renderProgress}%</span>
                  </div>
                  <div className="w-full h-2 bg-slate-800 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-gradient-to-r from-indigo-500 to-purple-500 transition-all duration-300"
                      style={{ width: `${renderProgress}%` }}
                    />
                  </div>
                </div>
                <button
                  onClick={handleCancelRender}
                  className="mt-2 px-4 py-1.5 rounded-lg border border-red-500/40 text-red-400 hover:bg-red-500/10 text-xs font-semibold transition-all"
                >
                  Cancel Rendering
                </button>
              </div>
            ) : exportResult ? (
              <div className="space-y-4">
                <div className="p-4 rounded-xl bg-emerald-950/30 border border-emerald-500/30 flex items-center gap-3">
                  <CheckCircle2 className="h-6 w-6 text-emerald-400 shrink-0" />
                  <div>
                    <h4 className="font-bold text-xs text-white">Master Render Complete</h4>
                    <p className="text-[10px] text-slate-400 font-mono">
                      {exportResult.width}x{exportResult.height} • {exportResult.duration_seconds.toFixed(1)}s • {exportResult.file_size_mb} MB
                    </p>
                  </div>
                </div>

                <div className="flex gap-2">
                  <button
                    onClick={() => setShowExportModal(false)}
                    className="flex-1 py-2.5 rounded-xl border border-slate-700 text-xs text-slate-400 hover:text-white"
                  >
                    Close
                  </button>
                  <a
                    href={exportResult.download_url}
                    download="omnicut_master.mp4"
                    className="flex-1 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-bold text-center shadow-lg shadow-indigo-600/30 flex items-center justify-center gap-1.5"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>Download MP4</span>
                  </a>
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                {renderError && (
                  <div className="p-3 bg-red-500/10 border border-red-500/30 rounded-xl text-xs text-red-400 flex items-start gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                    <span>{renderError}</span>
                  </div>
                )}

                {/* Aspect Ratio */}
                <div>
                  <label className="text-xs font-semibold text-slate-300 block mb-1.5">
                    Aspect Ratio
                  </label>
                  <div className="grid grid-cols-3 gap-2">
                    {[
                      { id: "16:9", label: "16:9 Landscape", sub: "YouTube" },
                      { id: "9:16", label: "9:16 Vertical", sub: "TikTok / Reels" },
                      { id: "1:1", label: "1:1 Square", sub: "Instagram" },
                    ].map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setExportAspectRatio(opt.id)}
                        className={`p-2 rounded-xl border text-left transition-all ${
                          exportAspectRatio === opt.id
                            ? "bg-indigo-600/20 border-indigo-500 text-white"
                            : "bg-[#141724] border-slate-800 text-slate-400 hover:border-slate-700"
                        }`}
                      >
                        <p className="font-bold text-xs">{opt.label}</p>
                        <p className="text-[10px] text-slate-500">{opt.sub}</p>
                      </button>
                    ))}
                  </div>
                </div>

                {/* Resolution & FPS */}
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-semibold text-slate-300 block mb-1.5">
                      Resolution
                    </label>
                    <div className="grid grid-cols-2 gap-1.5">
                      {["1080p", "720p"].map((res) => (
                        <button
                          key={res}
                          type="button"
                          onClick={() => setExportResolution(res)}
                          className={`py-1.5 px-2 rounded-lg border text-xs font-bold text-center ${
                            exportResolution === res
                              ? "bg-indigo-600/20 border-indigo-500 text-white"
                              : "bg-[#141724] border-slate-800 text-slate-400"
                          }`}
                        >
                          {res}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="text-xs font-semibold text-slate-300 block mb-1.5">
                      Frame Rate
                    </label>
                    <div className="grid grid-cols-3 gap-1">
                      {[24, 30, 60].map((f) => (
                        <button
                          key={f}
                          type="button"
                          onClick={() => setExportFps(f)}
                          className={`py-1.5 rounded-lg border text-xs font-mono font-bold text-center ${
                            exportFps === f
                              ? "bg-indigo-600/20 border-indigo-500 text-white"
                              : "bg-[#141724] border-slate-800 text-slate-400"
                          }`}
                        >
                          {f}fps
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                {/* Quality / CRF */}
                <div>
                  <label className="text-xs font-semibold text-slate-300 block mb-1.5">
                    Encoding Quality (H.264)
                  </label>
                  <div className="grid grid-cols-3 gap-2">
                    {[
                      { crf: 18, label: "Pro Quality", sub: "CRF 18" },
                      { crf: 22, label: "Balanced", sub: "CRF 22" },
                      { crf: 28, label: "Data Saver", sub: "CRF 28" },
                    ].map((opt) => (
                      <button
                        key={opt.crf}
                        type="button"
                        onClick={() => setExportQuality(opt.crf)}
                        className={`p-2 rounded-xl border text-left transition-all ${
                          exportQuality === opt.crf
                            ? "bg-indigo-600/20 border-indigo-500 text-white"
                            : "bg-[#141724] border-slate-800 text-slate-400 hover:border-slate-700"
                        }`}
                      >
                        <p className="font-bold text-xs">{opt.label}</p>
                        <p className="text-[10px] text-slate-500">{opt.sub}</p>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex gap-2 pt-2">
                  <button
                    onClick={() => setShowExportModal(false)}
                    className="flex-1 py-2.5 rounded-xl border border-slate-700 text-xs text-slate-400 hover:text-white"
                  >
                    Cancel
                  </button>
                  <button
                    onClick={handleTriggerExport}
                    className="flex-1 py-2.5 rounded-xl bg-gradient-to-r from-indigo-600 to-purple-600 hover:from-indigo-500 hover:to-purple-500 text-white text-xs font-bold shadow-lg shadow-indigo-600/30 flex items-center justify-center gap-1.5"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>Start Rendering</span>
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Toast Feedback Notification */}
      {toastMessage && (
        <div className="fixed bottom-6 right-6 z-50 bg-[#161928] border border-indigo-500/40 text-white px-4 py-2.5 rounded-xl shadow-2xl flex items-center gap-2 animate-in fade-in slide-in-from-bottom-2 text-xs font-semibold">
          <Sparkles className="h-4 w-4 text-indigo-400 shrink-0" />
          <span>{toastMessage}</span>
        </div>
      )}
    </div>
  );
}
