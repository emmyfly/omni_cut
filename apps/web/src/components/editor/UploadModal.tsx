"use client";

import React from "react";
import { UploadCloud } from "lucide-react";

interface UploadModalProps {
  showUploadModal: boolean;
  setShowUploadModal: (open: boolean) => void;
  isUploading: boolean;
  uploadProgress: number;
  uploadStatusText: string;
  handleFileUpload: (file: File) => void | Promise<void>;
}

/** Resumable chunked uploader modal for the editor. */
export function UploadModal({
  showUploadModal,
  setShowUploadModal,
  isUploading,
  uploadProgress,
  uploadStatusText,
  handleFileUpload,
}: UploadModalProps) {
  if (!showUploadModal) return null;
  return (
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
  );
}
