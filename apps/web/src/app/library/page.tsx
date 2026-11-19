"use client";

import { useMediaToken } from "../../lib/useMediaToken";
import React, { useEffect, useState, useRef } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  UploadCloud,
  FileVideo,
  Play,
  Trash2,
  RefreshCw,
  Search,
  CheckCircle2,
  AlertCircle,
  Clock,
  Film,
  Layers,
  X,
  Plus,
  Sparkles
} from "lucide-react";

import {
  fetchMediaLibrary,
  initAssetUpload,
  uploadAssetDirectStream,
  withMediaToken,
  deleteAsset
} from "../../lib/api";
import { Asset } from "../../types/timeline";

function formatBytes(bytes: number): string {
  if (bytes === 0) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${(bytes / Math.pow(k, i)).toFixed(1)} ${sizes[i]}`;
}

function formatDuration(sec: number): string {
  if (!sec) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function MediaLibraryPage() {
  useMediaToken(); // keeps media URLs authenticated and re-renders when the token refreshes
  const [assets, setAssets] = useState<Asset[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [searchTerm, setSearchTerm] = useState("");
  const [isUploading, setIsUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<number>(0);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [selectedAsset, setSelectedAsset] = useState<Asset | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const loadLibrary = async () => {
    setIsLoading(true);
    try {
      const data = await fetchMediaLibrary(searchTerm);
      setAssets(data);
    } catch (err) {
      console.error("Failed to load library:", err);
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    loadLibrary();
  }, [searchTerm]);

  const handleFileUpload = async (file: File) => {
    if (!file) return;

    // Validate size (2GB limit)
    if (file.size > 2 * 1024 * 1024 * 1024) {
      setUploadError("File exceeds the maximum 2GB size limit.");
      return;
    }

    setIsUploading(true);
    setUploadProgress(0);
    setUploadError(null);

    try {
      // 1. Initialize upload
      const initRes = await initAssetUpload({
        project_id: "",
        file_name: file.name,
        file_size_bytes: file.size,
        mime_type: file.type || "video/mp4",
      });

      // 2. Stream direct upload with real progress
      await uploadAssetDirectStream(initRes.asset_id, file, (percent) => {
        setUploadProgress(percent);
      });

      // 3. Reload library
      await loadLibrary();
    } catch (err: any) {
      setUploadError(err.message || "Failed to upload video");
    } finally {
      setIsUploading(false);
      setUploadProgress(0);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const handleDeleteAsset = async (assetId: string) => {
    try {
      await deleteAsset(assetId);
      setAssets((prev) => prev.filter((a) => a.id !== assetId));
      if (selectedAsset?.id === assetId) setSelectedAsset(null);
      setDeleteConfirmId(null);
    } catch (err: any) {
      alert(err.message || "Failed to delete asset");
    }
  };

  return (
    <div className="min-h-screen bg-[#08090d] text-slate-100 flex flex-col selection:bg-indigo-500 selection:text-white">
      {/* Header */}
      <header className="h-16 border-b border-[#1c1f2e] bg-[#0d0f17]/80 backdrop-blur-md px-6 flex items-center justify-between sticky top-0 z-30">
        <div className="flex items-center gap-3">
          <Link
            href="/"
            className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
          >
            <ArrowLeft className="h-4 w-4" />
          </Link>
          <div className="flex items-center gap-2">
            <div className="h-7 w-7 rounded-lg bg-indigo-600 flex items-center justify-center text-white">
              <Film className="h-4 w-4" />
            </div>
            <h1 className="font-bold text-sm text-white tracking-tight">
              Cloud Media Library
            </h1>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {/* Search Bar */}
          <div className="relative">
            <Search className="h-3.5 w-3.5 absolute left-3 top-3 text-slate-500" />
            <input
              type="text"
              placeholder="Search media files..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="pl-8 pr-4 py-1.5 bg-[#121522] border border-[#202538] rounded-xl text-xs text-white placeholder-slate-500 focus:outline-none focus:border-indigo-500 w-48 md:w-64 transition-colors"
            />
          </div>

          <Link
            href="/studio"
            className="flex items-center gap-1.5 px-3 py-1.5 border border-indigo-500/30 hover:border-indigo-400 bg-indigo-950/30 text-indigo-300 hover:text-white rounded-xl text-xs font-semibold transition-all"
          >
            <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
            <span>AI Video Studio</span>
          </Link>

          <button
            onClick={loadLibrary}
            className="p-2 text-slate-400 hover:text-white rounded-xl hover:bg-slate-800/60 transition-colors"
            title="Refresh library"
          >
            <RefreshCw className={`h-4 w-4 ${isLoading ? "animate-spin" : ""}`} />
          </button>

          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={isUploading}
            className="flex items-center gap-1.5 px-3.5 py-2 bg-indigo-600 hover:bg-indigo-500 text-white rounded-xl text-xs font-semibold shadow-md shadow-indigo-600/20 transition-all hover:scale-[1.02]"
          >
            <Plus className="h-4 w-4" />
            <span>Upload Video</span>
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept="video/*"
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.[0]) handleFileUpload(e.target.files[0]);
            }}
          />
        </div>
      </header>

      {/* Main Content Area */}
      <main className="flex-1 max-w-7xl w-full mx-auto p-6 md:p-8 space-y-6">
        {/* Upload Dropzone & Progress Section */}
        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            if (e.dataTransfer.files?.[0]) handleFileUpload(e.dataTransfer.files[0]);
          }}
          className={`border-2 border-dashed rounded-2xl p-6 text-center transition-all ${
            isUploading
              ? "border-indigo-500 bg-indigo-950/20"
              : "border-slate-800 hover:border-indigo-500/50 bg-[#0d0f17]/40"
          }`}
        >
          {isUploading ? (
            <div className="max-w-md mx-auto space-y-3 py-2">
              <div className="flex justify-between text-xs font-semibold">
                <span className="text-white">Uploading & Ingesting Video...</span>
                <span className="font-mono text-indigo-400">{uploadProgress}%</span>
              </div>
              <div className="h-2 w-full bg-slate-800 rounded-full overflow-hidden">
                <div
                  className="h-full bg-gradient-to-r from-indigo-500 to-purple-500 transition-all duration-150"
                  style={{ width: `${uploadProgress}%` }}
                />
              </div>
              <p className="text-[11px] text-slate-400">
                Generating 720p intra-refresh proxies & extracting audio peaks...
              </p>
            </div>
          ) : (
            <div
              onClick={() => fileInputRef.current?.click()}
              className="cursor-pointer space-y-2 py-4"
            >
              <div className="h-10 w-10 mx-auto rounded-xl bg-indigo-950/60 border border-indigo-500/30 flex items-center justify-center text-indigo-400">
                <UploadCloud className="h-5 w-5" />
              </div>
              <div>
                <p className="text-xs font-bold text-white">
                  Click to upload or drag and drop video files
                </p>
                <p className="text-[10px] text-slate-500 mt-0.5">
                  MP4, MOV, WebM, MKV up to 2GB (Non-destructive storage)
                </p>
              </div>
            </div>
          )}

          {uploadError && (
            <div className="mt-4 p-3 rounded-xl bg-rose-950/40 border border-rose-500/30 text-rose-300 text-xs flex items-center justify-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" />
              <span>{uploadError}</span>
            </div>
          )}
        </div>

        {/* Media Grid */}
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold uppercase tracking-wider text-slate-400">
              Uploaded Media ({assets.length})
            </h2>
          </div>

          {isLoading ? (
            <div className="py-20 flex flex-col items-center justify-center gap-3 text-slate-500">
              <div className="h-6 w-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
              <span className="text-xs font-medium">Loading media assets...</span>
            </div>
          ) : assets.length === 0 ? (
            <div className="border border-slate-800/80 rounded-2xl p-16 text-center text-slate-500 space-y-2">
              <FileVideo className="h-10 w-10 mx-auto text-slate-600 mb-2" />
              <p className="text-sm font-semibold text-slate-400">No media assets found</p>
              <p className="text-xs text-slate-500">Upload your first video to start building your library.</p>
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-4">
              {assets.map((asset) => (
                <div
                  key={asset.id}
                  className="rounded-2xl border border-[#1e2235] bg-[#0f111a] overflow-hidden hover:border-indigo-500/50 transition-all group flex flex-col justify-between"
                >
                  {/* Thumbnail / Video Poster Preview */}
                  <div
                    onClick={() => setSelectedAsset(asset)}
                    className="relative aspect-video bg-black cursor-pointer overflow-hidden flex items-center justify-center"
                  >
                    {asset.thumbnail_url ? (
                      <img
                        src={withMediaToken(asset.thumbnail_url)}
                        alt={asset.file_name}
                        className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-300"
                      />
                    ) : (
                      <div className="absolute inset-0 bg-gradient-to-br from-slate-900 to-indigo-950/30 flex items-center justify-center">
                        <Film className="h-8 w-8 text-indigo-400/30" />
                      </div>
                    )}

                    {/* Play Badge Overlay */}
                    <div className="absolute inset-0 bg-black/40 opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center">
                      <div className="h-10 w-10 rounded-full bg-indigo-600 text-white flex items-center justify-center shadow-lg transform group-hover:scale-110 transition-transform">
                        <Play className="h-4 w-4 ml-0.5 fill-current" />
                      </div>
                    </div>

                    {/* Duration Badge */}
                    {asset.duration_seconds > 0 && (
                      <span className="absolute bottom-2 right-2 px-1.5 py-0.5 rounded bg-black/80 font-mono text-[10px] text-slate-300 border border-white/10">
                        {formatDuration(asset.duration_seconds)}
                      </span>
                    )}

                    {/* Status Pill */}
                    <div className="absolute top-2 left-2 flex items-center gap-1">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[9px] font-bold uppercase tracking-wider ${
                          asset.status === "ready"
                            ? "bg-emerald-950/80 text-emerald-400 border border-emerald-500/30"
                            : asset.status === "processing"
                            ? "bg-amber-950/80 text-amber-400 border border-amber-500/30 animate-pulse"
                            : "bg-rose-950/80 text-rose-400 border border-rose-500/30"
                        }`}
                      >
                        {asset.status}
                      </span>
                      {asset.storage_key?.startsWith("mock://") && (
                        <span className="px-1.5 py-0.5 rounded-full text-[9px] font-bold uppercase tracking-wider bg-indigo-950/90 text-indigo-300 border border-indigo-500/40">
                          Mock AI
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Metadata Card Footer */}
                  <div className="p-3.5 space-y-2">
                    <div>
                      <h3
                        className="font-bold text-xs text-white truncate"
                        title={asset.file_name}
                      >
                        {asset.file_name}
                      </h3>
                      <div className="flex items-center gap-2 text-[10px] text-slate-400 mt-1">
                        <span>{formatBytes(asset.file_size_bytes)}</span>
                        {asset.width && asset.height && (
                          <>
                            <span>•</span>
                            <span>
                              {asset.width}x{asset.height}
                            </span>
                          </>
                        )}
                        {asset.fps && (
                          <>
                            <span>•</span>
                            <span>{asset.fps} fps</span>
                          </>
                        )}
                      </div>
                    </div>

                    {asset.status === "failed" && asset.error_message && (
                      <p className="text-[10px] text-rose-400 truncate" title={asset.error_message}>
                        ⚠ {asset.error_message}
                      </p>
                    )}

                    <div className="flex items-center justify-between pt-2 border-t border-slate-800/80">
                      <button
                        onClick={() => setSelectedAsset(asset)}
                        className="text-[11px] font-semibold text-indigo-400 hover:text-indigo-300"
                      >
                        Preview
                      </button>

                      {deleteConfirmId === asset.id ? (
                        <div className="flex items-center gap-1.5">
                          <button
                            onClick={() => handleDeleteAsset(asset.id)}
                            className="px-2 py-0.5 rounded bg-rose-600 text-white text-[10px] font-bold"
                          >
                            Confirm
                          </button>
                          <button
                            onClick={() => setDeleteConfirmId(null)}
                            className="text-[10px] text-slate-400 hover:text-white"
                          >
                            Cancel
                          </button>
                        </div>
                      ) : (
                        <button
                          onClick={() => setDeleteConfirmId(asset.id)}
                          className="p-1 rounded text-slate-500 hover:text-rose-400 transition-colors"
                          title="Delete media"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </main>

      {/* Video Preview Modal */}
      {selectedAsset && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-sm p-4">
          <div className="bg-[#11131c] border border-slate-800 rounded-2xl max-w-2xl w-full p-5 shadow-2xl relative space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Film className="h-4 w-4 text-indigo-400" />
                <h3 className="font-bold text-sm text-white truncate max-w-md">
                  {selectedAsset.file_name}
                </h3>
              </div>
              <button
                onClick={() => setSelectedAsset(null)}
                className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Video Player */}
            <div className="aspect-video bg-black rounded-xl overflow-hidden border border-slate-800 relative flex items-center justify-center">
              {selectedAsset.storage_key?.startsWith("mock://") ? (
                <div className="p-6 text-center space-y-2.5">
                  <span className="px-3 py-1 rounded-full bg-indigo-500/10 border border-indigo-500/30 text-indigo-300 font-bold text-xs uppercase tracking-wider inline-block">
                    Synthetic Mock Output
                  </span>
                  <p className="text-xs text-slate-300 max-w-sm mx-auto leading-relaxed">
                    This video was generated via OmniCut AI Video Mock Provider during testing. Playback and download are disabled for mock:// URIs.
                  </p>
                  <code className="text-[10px] text-slate-500 block break-all font-mono bg-black/60 px-3 py-1.5 rounded-lg border border-slate-800">
                    {selectedAsset.storage_key}
                  </code>
                </div>
              ) : (
                <video
                  src={withMediaToken(`/api/v1/assets/${selectedAsset.id}/preview`)}
                  controls
                  autoPlay
                  className="w-full h-full object-contain"
                />
              )}
            </div>

            {/* Technical Metadata Inspector */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs bg-[#0b0d14] p-3 rounded-xl border border-slate-800/80 font-mono">
              <div>
                <span className="text-slate-500 block text-[10px] uppercase">Duration</span>
                <span className="text-white font-bold">{selectedAsset.duration_seconds.toFixed(2)}s</span>
              </div>
              <div>
                <span className="text-slate-500 block text-[10px] uppercase">Resolution</span>
                <span className="text-white font-bold">
                  {selectedAsset.width ? `${selectedAsset.width}x${selectedAsset.height}` : "Unknown"}
                </span>
              </div>
              <div>
                <span className="text-slate-500 block text-[10px] uppercase">Codec</span>
                <span className="text-white font-bold">{selectedAsset.video_codec || "H.264"}</span>
              </div>
              <div>
                <span className="text-slate-500 block text-[10px] uppercase">File Size</span>
                <span className="text-white font-bold">{formatBytes(selectedAsset.file_size_bytes)}</span>
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                onClick={() => setSelectedAsset(null)}
                className="px-4 py-2 rounded-xl border border-slate-700 text-xs font-semibold text-slate-300 hover:text-white transition-colors"
              >
                Close Preview
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

