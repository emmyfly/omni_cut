/**
 * Exports a simple edit on the user's own device with the browser's video codecs (WebCodecs).
 *
 * The library (mediabunny) only reads and writes the MP4 container. The decode -> encode loop is ours,
 * because of what was measured on an Android phone (Nov 2026):
 *  - the hardware decoder and the hardware encoder used together ran ~10x slower than either alone
 *    (0.22x real time); with software decoding the same export ran at ~2.2x. Phones differ, so a short
 *    trial picks the faster decoder setting on each device and remembers it.
 *  - in the default "variable" mode the encoder ignored the requested bitrate (~2.4 Mbps whatever was
 *    asked); "constant" mode respected it.
 * Sound is copied packet by packet (no re-encode), so cuts in the sound land within half a packet (~11 ms).
 */
import { containRect, keepAudioPacket, mapFrameTime, type DevicePlan, type PlanAsset, type Segment } from "./plan";

export type ReadyPlan = Extract<DevicePlan, { ok: true }>;

export class DeviceExportUnsupported extends Error {}

export interface DeviceExportResult {
  blob: Blob;
  bytes: number;
  durationSeconds: number;
  width: number;
  height: number;
  decoderSetting: HardwareAcceleration;
  seconds: number;
}

export interface DeviceExportOptions {
  onProgress?: (fraction: number, stage: string) => void;
  signal?: AbortSignal;
}

const DECODER_PREF_KEY = "omnicut.deviceExport.decoderSetting.v1";
const DECODER_PREF_MAX_AGE_MS = 7 * 24 * 3600 * 1000;
const TRIAL_FRAMES = 45;
const KEYFRAME_EVERY_US = 2_000_000;
const QUEUE_LIMIT = 8;

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** True when this browser has the APIs a device export needs. Codec support is checked when exporting. */
export function deviceExportAvailable(): boolean {
  return typeof window !== "undefined" && typeof VideoEncoder !== "undefined" &&
    typeof VideoDecoder !== "undefined" && typeof OffscreenCanvas !== "undefined";
}

function checkAbort(signal?: AbortSignal) {
  if (signal?.aborted) throw new DOMException("Export cancelled", "AbortError");
}

async function pickEncoderConfig(width: number, height: number, bitrate: number): Promise<VideoEncoderConfig> {
  const base = { width, height, bitrate, framerate: 30, latencyMode: "quality" as const, avc: { format: "avc" as const } };
  for (const codec of ["avc1.4d0028", "avc1.640028", "avc1.42e028"]) {
    for (const bitrateMode of ["constant", undefined] as const) {
      const cfg: VideoEncoderConfig = { ...base, codec, ...(bitrateMode ? { bitrateMode } : {}) };
      try { if ((await VideoEncoder.isConfigSupported(cfg)).supported) return cfg; } catch { /* try the next one */ }
    }
  }
  throw new DeviceExportUnsupported("This device cannot encode H.264 video at this size.");
}

function readCachedDecoderSetting(): HardwareAcceleration | null {
  try {
    const raw = localStorage.getItem(DECODER_PREF_KEY);
    if (!raw) return null;
    const v = JSON.parse(raw);
    if (v && v.ua === navigator.userAgent && Date.now() - v.at < DECODER_PREF_MAX_AGE_MS) return v.setting;
  } catch { /* storage unavailable: just run the trial */ }
  return null;
}

function writeCachedDecoderSetting(setting: HardwareAcceleration) {
  try { localStorage.setItem(DECODER_PREF_KEY, JSON.stringify({ setting, ua: navigator.userAgent, at: Date.now() })); } catch { /* fine */ }
}

/** Draws a source frame into the output canvas: contain-fit, centred, black bars, rotation applied. */
function drawFrame(ctx: OffscreenCanvasRenderingContext2D, frame: VideoFrame, rotation: number, outW: number, outH: number) {
  const fw = frame.visibleRect?.width ?? frame.codedWidth, fh = frame.visibleRect?.height ?? frame.codedHeight;
  const quarter = rotation % 180 !== 0;
  const r = containRect(quarter ? fh : fw, quarter ? fw : fh, outW, outH);
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, outW, outH);
  if (!rotation) { ctx.drawImage(frame, r.x, r.y, r.w, r.h); return; }
  ctx.save();
  ctx.translate(r.x + r.w / 2, r.y + r.h / 2);
  ctx.rotate((rotation * Math.PI) / 180);
  const dw = quarter ? r.h : r.w, dh = quarter ? r.w : r.h;
  ctx.drawImage(frame, -dw / 2, -dh / 2, dw, dh);
  ctx.restore();
}

interface Source {
  input: any;
  video: any;
  audio: any | null;
  videoConfig: VideoDecoderConfig;
  audioConfig: AudioDecoderConfig | null;
  rotation: number;
  width: number;
  height: number;
}

export async function exportOnDevice(
  plan: ReadyPlan,
  /** Each clip's media: a link, or the file itself when it is already on this device (saves a download). */
  media: Record<string, string | Blob>,
  assets: Record<string, PlanAsset>,
  opts: DeviceExportOptions = {},
): Promise<DeviceExportResult> {
  if (!deviceExportAvailable()) throw new DeviceExportUnsupported("This browser cannot export video by itself.");
  const { signal } = opts;
  const progress = (f: number, stage: string) => opts.onProgress?.(Math.max(0, Math.min(1, f)), stage);
  const mb: any = await import("mediabunny");
  const started = performance.now();

  // ---- open each clip's media and check the device can handle it
  progress(0, "Reading your clips…");
  const sources = new Map<string, Source>();
  for (const seg of plan.segments) {
    if (sources.has(seg.assetId)) continue;
    const m = media[seg.assetId];
    if (!m) throw new DeviceExportUnsupported("A clip's media link is missing.");
    const source = typeof m === "string" ? new mb.UrlSource(m) : new mb.BlobSource(m);
    const input = new mb.Input({ source, formats: mb.ALL_FORMATS });
    const video = await input.getPrimaryVideoTrack();
    if (!video) throw new DeviceExportUnsupported("A clip has no picture this browser can read.");
    const videoConfig: VideoDecoderConfig = { ...(await video.getDecoderConfig()) };
    // Rotation is applied when drawing, so frames must come out of the decoder unrotated
    delete (videoConfig as any).rotation; delete (videoConfig as any).flip;
    try {
      if (!(await VideoDecoder.isConfigSupported(videoConfig)).supported) throw new Error();
    } catch { throw new DeviceExportUnsupported("This device cannot decode one of the clips."); }
    const rotation = (((await video.getRotation()) % 360) + 360) % 360;
    const width = video.displayWidth, height = video.displayHeight;
    const a = assets[seg.assetId];
    if (a?.width && a?.height && width * height < 0.9 * a.width * a.height) {
      throw new DeviceExportUnsupported("Only a smaller preview copy of a clip is available, so the server will export it at full quality.");
    }
    let audio = null, audioConfig: AudioDecoderConfig | null = null;
    if (!plan.muteAudio) {
      audio = await input.getPrimaryAudioTrack();
      if (audio) {
        if (audio.codec !== "aac") throw new DeviceExportUnsupported("A clip's sound format is handled on the server.");
        audioConfig = await audio.getDecoderConfig();
      }
    }
    sources.set(seg.assetId, { input, video, audio, videoConfig, audioConfig, rotation, width, height });
  }

  // Copied sound must be one continuous format across all clips
  const withAudio = Array.from(sources.values()).filter((s) => s.audio);
  if (withAudio.length && withAudio.length !== sources.size) throw new DeviceExportUnsupported("Some clips have sound and some do not; the server mixes those.");
  const audioConfig = withAudio[0]?.audioConfig ?? null;
  for (const s of withAudio) {
    const c = s.audioConfig!;
    if (c.sampleRate !== audioConfig!.sampleRate || c.numberOfChannels !== audioConfig!.numberOfChannels || c.codec !== audioConfig!.codec) {
      throw new DeviceExportUnsupported("The clips' sound formats differ; the server mixes those.");
    }
  }

  const encoderConfig = await pickEncoderConfig(plan.width, plan.height, plan.videoBitrate);
  checkAbort(signal);

  // ---- pick the decoder setting that is fastest on this device (short trial, remembered for a week)
  let decoderSetting = readCachedDecoderSetting();
  if (!decoderSetting) {
    progress(0, "Checking this device's speed…");
    decoderSetting = await chooseDecoderSetting(sources.get(plan.segments[0].assetId)!, plan.segments[0], encoderConfig, plan, signal);
    writeCachedDecoderSetting(decoderSetting);
  }

  // ---- output file
  const output = new mb.Output({ format: new mb.Mp4OutputFormat({ fastStart: "in-memory" }), target: new mb.BufferTarget() });
  const videoOut = new mb.EncodedVideoPacketSource("avc");
  output.addVideoTrack(videoOut);
  const audioOut = audioConfig ? new mb.EncodedAudioPacketSource("aac") : null;
  if (audioOut) output.addAudioTrack(audioOut);
  await output.start();

  let failure: unknown = null;
  let muxChain: Promise<unknown> = Promise.resolve();
  const encoder = new VideoEncoder({
    output: (chunk, meta) => {
      const packet = mb.EncodedPacket.fromEncodedChunk(chunk);
      muxChain = muxChain.then(() => videoOut.add(packet, meta)).catch((e) => { failure = failure || e; });
    },
    error: (e) => { failure = failure || e; },
  });
  encoder.configure(encoderConfig);

  const canvas = new OffscreenCanvas(plan.width, plan.height);
  const ctx = canvas.getContext("2d")!;
  let lastTs = -1, lastKeyTs = -Infinity;

  // ---- sound, copied alongside the picture so the file writer can interleave the two
  const audioJob = audioOut ? copyAudio(mb, plan.segments, sources, audioOut, audioConfig!, signal) : Promise.resolve();
  audioJob.catch((e) => { failure = failure || e; });

  try {
    let doneSeconds = 0;
    for (const seg of plan.segments) {
      const src = sources.get(seg.assetId)!;
      const direct = src.rotation === 0 && src.width === plan.width && src.height === plan.height;
      const decoder = new VideoDecoder({
        output: (frame) => {
          const t = mapFrameTime(seg, frame.timestamp / 1e6);
          const ts = t === null ? -1 : Math.round(t * 1e6);
          if (t === null || ts <= lastTs) { frame.close(); return; }
          lastTs = ts;
          let out: VideoFrame;
          if (direct) {
            out = new VideoFrame(frame, { timestamp: ts });
          } else {
            drawFrame(ctx, frame, src.rotation, plan.width, plan.height);
            out = new VideoFrame(canvas, { timestamp: ts });
          }
          frame.close();
          const key = ts - lastKeyTs >= KEYFRAME_EVERY_US;
          if (key) lastKeyTs = ts;
          encoder.encode(out, { keyFrame: key });
          out.close();
        },
        error: (e) => { failure = failure || e; },
      });
      decoder.configure({ ...src.videoConfig, hardwareAcceleration: decoderSetting });
      const sink = new mb.EncodedPacketSink(src.video);
      const start = (await sink.getKeyPacket(seg.sourceIn)) ?? (await sink.getFirstPacket());
      for await (const p of sink.packets(start)) {
        checkAbort(signal);
        if (failure) throw failure;
        if (p.type === "key" && p.timestamp >= seg.sourceOut) break;   // nothing after this keyframe is needed
        decoder.decode(p.toEncodedVideoChunk());
        while (decoder.decodeQueueSize > QUEUE_LIMIT || encoder.encodeQueueSize > QUEUE_LIMIT) await sleep(1);
        const within = Math.max(0, Math.min(p.timestamp, seg.sourceOut) - seg.sourceIn);
        progress((doneSeconds + within) / plan.durationSeconds, "Exporting on this device…");
      }
      await decoder.flush();
      decoder.close();
      doneSeconds += seg.sourceOut - seg.sourceIn;
      if (failure) throw failure;
    }
    await encoder.flush();
    await muxChain;
    await audioJob;
    if (failure) throw failure;
    videoOut.close();
    audioOut?.close();
    progress(1, "Finishing the file…");
    await output.finalize();
  } catch (e) {
    try { encoder.close(); } catch { /* already closed */ }
    try { await output.cancel(); } catch { /* nothing to cancel */ }
    throw e;
  } finally {
    for (const s of Array.from(sources.values())) { try { s.input.dispose?.(); } catch { /* fine */ } }
  }
  try { encoder.close(); } catch { /* fine */ }

  const buffer: ArrayBuffer = output.target.buffer;
  await verifyOutput(mb, buffer, plan, !!audioOut);
  return {
    blob: new Blob([buffer], { type: "video/mp4" }),
    bytes: buffer.byteLength,
    durationSeconds: plan.durationSeconds,
    width: plan.width,
    height: plan.height,
    decoderSetting,
    seconds: (performance.now() - started) / 1000,
  };
}

/** Copy the sound packets of every segment onto the export timeline, back to back without overlaps. */
async function copyAudio(mb: any, segments: Segment[], sources: Map<string, Source>, out: any, config: AudioDecoderConfig, signal?: AbortSignal) {
  let prevEnd = 0, first = true;
  for (const seg of segments) {
    const src = sources.get(seg.assetId)!;
    const mbSink = new mb.EncodedPacketSink(src.audio);
    const start = (await mbSink.getPacket(seg.sourceIn)) ?? (await mbSink.getFirstPacket());
    if (!start) continue;
    for await (const p of mbSink.packets(start)) {
      checkAbort(signal);
      if (p.timestamp >= seg.sourceOut) break;
      if (!keepAudioPacket(seg, p.timestamp, p.duration)) continue;
      // True position on the export timeline; nudged only to avoid overlapping the previous packet,
      // so any error stays within one packet at each cut and never accumulates.
      const ts = Math.max(prevEnd, seg.timelineIn + (p.timestamp - seg.sourceIn), 0);
      await out.add(p.clone({ timestamp: ts }), first ? { decoderConfig: config } : undefined);
      first = false;
      prevEnd = ts + p.duration;
    }
  }
}

/** Decode + encode a few frames with each decoder setting and keep the faster one. */
async function chooseDecoderSetting(src: Source, seg: Segment, encoderConfig: VideoEncoderConfig, plan: ReadyPlan, signal?: AbortSignal): Promise<HardwareAcceleration> {
  const mb: any = await import("mediabunny");
  const candidates: HardwareAcceleration[] = [];
  for (const hw of ["prefer-software", "no-preference"] as HardwareAcceleration[]) {
    try { if ((await VideoDecoder.isConfigSupported({ ...src.videoConfig, hardwareAcceleration: hw })).supported) candidates.push(hw); } catch { /* skip */ }
  }
  if (candidates.length <= 1) return candidates[0] ?? "no-preference";
  let best: HardwareAcceleration = candidates[0], bestRate = -1;
  for (const hw of candidates) {
    checkAbort(signal);
    let frames = 0, err: unknown = null;
    const enc = new VideoEncoder({ output: () => { /* discard */ }, error: (e) => { err = e; } });
    enc.configure(encoderConfig);
    const canvas = new OffscreenCanvas(plan.width, plan.height), ctx = canvas.getContext("2d")!;
    const dec = new VideoDecoder({
      output: (f) => {
        drawFrame(ctx, f, src.rotation, plan.width, plan.height);
        const v = new VideoFrame(canvas, { timestamp: f.timestamp });
        f.close(); enc.encode(v); v.close(); frames++;
      },
      error: (e) => { err = e; },
    });
    dec.configure({ ...src.videoConfig, hardwareAcceleration: hw });
    const sink = new mb.EncodedPacketSink(src.video);
    const start = (await sink.getKeyPacket(seg.sourceIn)) ?? (await sink.getFirstPacket());
    const t0 = performance.now();
    let fed = 0;
    for await (const p of sink.packets(start)) {
      if (err || fed >= TRIAL_FRAMES) break;
      dec.decode(p.toEncodedVideoChunk()); fed++;
      while (dec.decodeQueueSize > QUEUE_LIMIT || enc.encodeQueueSize > QUEUE_LIMIT) await sleep(1);
    }
    try { await dec.flush(); await enc.flush(); } catch { err = err || "flush failed"; }
    const rate = err ? 0 : frames / ((performance.now() - t0) / 1000);
    try { dec.close(); enc.close(); } catch { /* fine */ }
    if (rate > bestRate) { bestRate = rate; best = hw; }
  }
  return best;
}

/** Read the finished file back: it must have a picture, the expected length, and sound when expected. */
async function verifyOutput(mb: any, buffer: ArrayBuffer, plan: ReadyPlan, expectAudio: boolean) {
  const back = new mb.Input({ source: new mb.BufferSource(buffer), formats: mb.ALL_FORMATS });
  const v = await back.getPrimaryVideoTrack();
  const a = await back.getPrimaryAudioTrack();
  const d = await back.computeDuration();
  const tolerance = Math.max(0.5, 0.02 * plan.durationSeconds);
  if (!v) throw new Error("The exported file has no picture.");
  if (expectAudio && !a) throw new Error("The exported file lost its sound.");
  if (Math.abs(d - plan.durationSeconds) > tolerance) {
    throw new Error(`The exported file is ${d.toFixed(1)} s long instead of ${plan.durationSeconds.toFixed(1)} s.`);
  }
}
