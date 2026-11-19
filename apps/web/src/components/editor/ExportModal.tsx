"use client";

import React from "react";
import { AlertCircle, CheckCircle2, Download } from "lucide-react";
import { withMediaToken } from "../../lib/api";

export interface ExportResult {
  download_url: string;
  file_size_mb: number;
  duration_seconds: number;
  width: number;
  height: number;
}

interface ExportModalProps {
  showExportModal: boolean;
  setShowExportModal: (open: boolean) => void;
  isExporting: boolean;
  renderProgress: number;
  renderStage: string;
  renderError: string | null;
  exportResult: ExportResult | null;
  exportAspectRatio: string;
  setExportAspectRatio: React.Dispatch<React.SetStateAction<string>>;
  exportResolution: string;
  setExportResolution: React.Dispatch<React.SetStateAction<string>>;
  exportFps: number;
  setExportFps: React.Dispatch<React.SetStateAction<number>>;
  exportQuality: number;
  setExportQuality: React.Dispatch<React.SetStateAction<number>>;
  handleTriggerExport: () => void | Promise<void>;
  handleCancelRender: () => void | Promise<void>;
}

/** Master render / export settings modal for the editor. */
export function ExportModal({
  showExportModal,
  setShowExportModal,
  isExporting,
  renderProgress,
  renderStage,
  renderError,
  exportResult,
  exportAspectRatio,
  setExportAspectRatio,
  exportResolution,
  setExportResolution,
  exportFps,
  setExportFps,
  exportQuality,
  setExportQuality,
  handleTriggerExport,
  handleCancelRender,
}: ExportModalProps) {
  if (!showExportModal) return null;
  return (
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
                href={withMediaToken(exportResult.download_url)}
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
  );
}
