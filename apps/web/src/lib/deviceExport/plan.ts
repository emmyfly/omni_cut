/**
 * Export on the user's own device: which edits qualify, and the plan the device exporter follows.
 *
 * Background (measured on an Android phone, Nov 2026): the phone exported a 118 s clip in 84.5 s, while the
 * free server needs about 5 minutes per minute of video. Only simple edits qualify for now, so the result
 * matches what the server would make: one video track of cuts laid end to end, at normal speed and volume,
 * without captions, transitions, transforms, extra audio, noise removal or a file size limit. Anything else
 * goes to the server, which handles all of those.
 *
 * This file is pure (no browser APIs) so it can be tested in Node.
 */
import type { TimelineData, Clip } from "../../types/timeline";

export interface PlanAsset {
  id: string;
  width?: number | null;
  height?: number | null;
  duration_seconds?: number | null;
  file_size_bytes?: number | null;
  fps?: number | null;
  mime_type?: string | null;
  file_name?: string | null;
}

export interface ExportRequest {
  width: number;
  height: number;
  sizeLimitMb: number | null;
  denoise: boolean;
  /** Frame rate asked for. The device keeps each clip's own rate, so it must match. */
  fps?: number;
}

export interface Segment {
  assetId: string;
  sourceIn: number;
  sourceOut: number;
  timelineIn: number;
}

export type DevicePlan =
  | { ok: true; segments: Segment[]; width: number; height: number; durationSeconds: number; videoBitrate: number; muteAudio: boolean }
  | { ok: false; reason: string };

/** Clips may touch with this much slack (seconds) and still count as laid end to end. */
export const JOIN_TOLERANCE = 0.05;
export const MAX_PIXELS = 1920 * 1080;
export const MIN_VIDEO_BITRATE = 400_000;
export const MAX_VIDEO_BITRATE = 2_500_000;
/** Re-encoding loses some quality, so allow somewhat more than the source's own bitrate. */
export const SOURCE_BITRATE_HEADROOM = 1.5;

const no = (reason: string): DevicePlan => ({ ok: false, reason });

function isImage(a: PlanAsset): boolean {
  if (a.mime_type && a.mime_type.toLowerCase().startsWith("image/")) return true;
  return !!a.file_name && /\.(jpg|jpeg|png|webp|gif|svg)$/i.test(a.file_name);
}

function hasTransform(c: Clip): boolean {
  const t = c.transforms;
  if (!t) return false;
  const crop = t.crop;
  const cropped = !!crop && (crop.top || crop.bottom || crop.left || crop.right);
  return (t.scale !== undefined && t.scale !== 1) || !!t.x || !!t.y || !!t.rotation || !!cropped;
}

function hasTransition(c: Clip): boolean {
  const real = (tr?: { type?: string }) => !!tr && tr.type !== "none" && tr.type !== "cut";
  return real(c.transition_in) || real(c.transition_out);
}

/** Video bitrate for the export: near the source's own, within sensible bounds. */
export function chooseVideoBitrate(assets: PlanAsset[]): number {
  let srcBps = 0;
  for (const a of assets) {
    if (a.file_size_bytes && a.duration_seconds && a.duration_seconds > 0) {
      srcBps = Math.max(srcBps, (a.file_size_bytes * 8) / a.duration_seconds);
    }
  }
  if (!srcBps) return MAX_VIDEO_BITRATE;
  return Math.round(Math.min(MAX_VIDEO_BITRATE, Math.max(MIN_VIDEO_BITRATE, srcBps * SOURCE_BITRATE_HEADROOM)));
}

export function planDeviceExport(timeline: TimelineData, assets: Record<string, PlanAsset>, req: ExportRequest): DevicePlan {
  if (req.sizeLimitMb) return no("A file size limit is handled on the server, which guarantees the size.");
  if (req.denoise) return no("Noise removal is done on the server.");
  if (!(req.width > 0 && req.height > 0) || req.width % 2 || req.height % 2) return no("The export size is not supported on this device.");
  if (req.width * req.height > MAX_PIXELS) return no("Exports larger than 1080p are done on the server.");

  const tracks = timeline.tracks || [];
  for (const t of tracks) {
    if (t.type === "caption" && (t.cues || []).length) return no("Captions are added on the server for now.");
    if (t.type === "audio" && (t.clips || []).length) return no("Extra audio tracks are mixed on the server.");
    if (t.type === "effect" && (t.clips || []).length) return no("Effects are rendered on the server.");
    if ((t.transitions || []).some((tr) => tr.type !== "none" && tr.type !== "cut")) return no("Transitions are rendered on the server.");
  }
  const videoTracks = tracks.filter((t) => t.type === "video" && (t.clips || []).length);
  if (videoTracks.length === 0) return no("There is nothing on the timeline to export.");
  if (videoTracks.length > 1) return no("Several video layers are combined on the server.");
  const track = videoTracks[0];

  const clips = [...track.clips].sort((a, b) => a.timeline_in - b.timeline_in);
  const segments: Segment[] = [];
  const used: PlanAsset[] = [];
  let cursor = 0;
  for (const c of clips) {
    const a = assets[c.asset_id];
    if (!a) return no("A clip's media is missing.");
    if (isImage(a)) return no("Still images are rendered on the server.");
    if ((c.speed ?? 1) !== 1) return no("Speed changes are rendered on the server.");
    if (req.fps && a.fps && Math.abs(a.fps - req.fps) > 0.5) return no(`Changing the frame rate to ${req.fps} fps is done on the server.`);
    if ((c.volume ?? 1) !== 1) return no("Volume changes are mixed on the server.");
    if (hasTransform(c)) return no("Zoom, crop and position changes are rendered on the server.");
    if (hasTransition(c)) return no("Transitions are rendered on the server.");
    const len = c.source_out - c.source_in;
    if (!(len > 0)) return no("A clip has no length.");
    if (Math.abs(c.timeline_out - c.timeline_in - len) > JOIN_TOLERANCE) return no("A clip's timing is inconsistent.");
    if (Math.abs(c.timeline_in - cursor) > JOIN_TOLERANCE) {
      return no(c.timeline_in > cursor ? "Gaps between clips are filled on the server." : "Overlapping clips are combined on the server.");
    }
    segments.push({ assetId: c.asset_id, sourceIn: c.source_in, sourceOut: c.source_out, timelineIn: cursor });
    cursor += len;
    if (!used.includes(a)) used.push(a);
  }

  return {
    ok: true,
    segments,
    width: req.width,
    height: req.height,
    durationSeconds: cursor,
    videoBitrate: chooseVideoBitrate(used),
    muteAudio: !!track.muted,
  };
}

// ---------------------------------------------------------------- timing helpers used by the exporter

/**
 * Where a decoded source frame lands on the export timeline, or null if it is outside the segment.
 * Times in seconds. A frame belongs to [sourceIn, sourceOut); a hair of slack absorbs rounding.
 */
export function mapFrameTime(seg: Segment, sourceTime: number, eps = 1e-4): number | null {
  if (sourceTime < seg.sourceIn - eps || sourceTime >= seg.sourceOut - eps) return null;
  return seg.timelineIn + Math.max(0, sourceTime - seg.sourceIn);
}

/**
 * Whether a copied audio packet belongs to a segment. Audio packets cannot be cut, so a packet is kept
 * when most of it lies inside the segment; the error at each cut is at most half a packet (about 11 ms for AAC).
 */
export function keepAudioPacket(seg: Segment, start: number, duration: number): boolean {
  const mid = start + duration / 2;
  return mid >= seg.sourceIn && mid < seg.sourceOut;
}

/** Contain-fit a source frame into the output, centred, like the server's scale+pad. Even pixel values. */
export function containRect(srcW: number, srcH: number, outW: number, outH: number) {
  const k = Math.min(outW / srcW, outH / srcH);
  const w = Math.round((srcW * k) / 2) * 2, h = Math.round((srcH * k) / 2) * 2;
  return { x: Math.round((outW - w) / 2), y: Math.round((outH - h) / 2), w, h };
}
