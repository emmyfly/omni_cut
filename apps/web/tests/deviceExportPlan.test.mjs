import test from "node:test";
import assert from "node:assert/strict";
import {
  planDeviceExport, chooseVideoBitrate, mapFrameTime, keepAudioPacket, containRect,
  MAX_VIDEO_BITRATE, MIN_VIDEO_BITRATE,
} from "../src/lib/deviceExport/plan.ts";

const phoneClip = { id: "a1", width: 664, height: 1280, duration_seconds: 117.9, file_size_bytes: 5_415_210, fps: 30, mime_type: "video/mp4", file_name: "clip.mp4" };
const req = { width: 720, height: 1280, sizeLimitMb: null, denoise: false };

function clip(id, tin, tout, sin, extra = {}) {
  return { id, asset_id: "a1", timeline_in: tin, timeline_out: tout, source_in: sin, source_out: sin + (tout - tin), speed: 1, volume: 1, ...extra };
}
function timeline(clips, extraTracks = [], trackExtra = {}) {
  return {
    version: 1, canvas: { width: 720, height: 1280, fps: 30, aspect_ratio: "9:16" }, duration_seconds: 0,
    tracks: [{ id: "v", name: "Video", type: "video", muted: false, locked: false, order: 0, clips, ...trackExtra }, ...extraTracks],
  };
}

test("jump cuts laid end to end become a device plan", () => {
  // silence removal: keep 0-4, 5-9.5, 12-20 of the source, rippled together
  const tl = timeline([clip("c1", 0, 4, 0), clip("c2", 4, 8.5, 5), clip("c3", 8.5, 16.5, 12)]);
  const plan = planDeviceExport(tl, { a1: phoneClip }, req);
  assert.equal(plan.ok, true, plan.reason);
  assert.deepEqual(plan.segments.map((s) => [s.sourceIn, s.sourceOut, s.timelineIn]), [[0, 4, 0], [5, 9.5, 4], [12, 20, 8.5]]);
  assert.equal(plan.durationSeconds, 16.5);
  assert.equal(plan.muteAudio, false);
  assert.deepEqual([plan.width, plan.height], [720, 1280]);
});

test("clips are put in timeline order whatever order they are stored in", () => {
  const tl = timeline([clip("c2", 4, 8, 10), clip("c1", 0, 4, 0)]);
  const plan = planDeviceExport(tl, { a1: phoneClip }, req);
  assert.equal(plan.ok, true, plan.reason);
  assert.deepEqual(plan.segments.map((s) => s.sourceIn), [0, 10]);
});

test("a muted video track exports without sound", () => {
  const plan = planDeviceExport(timeline([clip("c1", 0, 4, 0)], [], { muted: true }), { a1: phoneClip }, req);
  assert.equal(plan.ok, true);
  assert.equal(plan.muteAudio, true);
});

test("anything the device cannot reproduce goes to the server, with a reason", () => {
  const cases = [
    ["size limit", timeline([clip("c1", 0, 4, 0)]), { ...req, sizeLimitMb: 8 }, /size limit/],
    ["noise removal", timeline([clip("c1", 0, 4, 0)]), { ...req, denoise: true }, /Noise/],
    ["bigger than 1080p", timeline([clip("c1", 0, 4, 0)]), { ...req, width: 2160, height: 3840 }, /1080p/],
    ["captions", timeline([clip("c1", 0, 4, 0)], [{ id: "cap", type: "caption", clips: [], cues: [{ id: "q", start: 0, end: 1, text: "hi" }] }]), req, /Captions/],
    ["extra audio", timeline([clip("c1", 0, 4, 0)], [{ id: "mus", type: "audio", clips: [clip("m", 0, 4, 0)] }]), req, /audio/],
    ["speed", timeline([clip("c1", 0, 4, 0, { speed: 2 })]), req, /Speed/],
    ["volume", timeline([clip("c1", 0, 4, 0, { volume: 0.5 })]), req, /Volume/],
    ["zoom", timeline([clip("c1", 0, 4, 0, { transforms: { scale: 1.2 } })]), req, /Zoom/],
    ["crop", timeline([clip("c1", 0, 4, 0, { transforms: { crop: { top: 10, bottom: 0, left: 0, right: 0 } } })]), req, /crop/],
    ["transition", timeline([clip("c1", 0, 4, 0, { transition_out: { id: "t", type: "crossfade", duration_seconds: 0.5 } })]), req, /Transitions/],
    ["gap", timeline([clip("c1", 0, 4, 0), clip("c2", 5, 8, 6)]), req, /Gaps/],
    ["overlap", timeline([clip("c1", 0, 4, 0), clip("c2", 3, 8, 6)]), req, /Overlapping/],
    ["empty", timeline([]), req, /nothing/],
  ];
  for (const [name, tl, r, why] of cases) {
    const plan = planDeviceExport(tl, { a1: phoneClip }, r);
    assert.equal(plan.ok, false, `${name} should go to the server`);
    assert.match(plan.reason, why, name);
  }
});

test("harmless settings do not block a device export", () => {
  const tl = timeline([clip("c1", 0, 4, 0, {
    transforms: { scale: 1, x: 0, y: 0, rotation: 0, crop: { top: 0, bottom: 0, left: 0, right: 0 } },
    transition_in: { id: "t", type: "cut", duration_seconds: 0 },
  })], [{ id: "cap", type: "caption", clips: [], cues: [] }]);
  assert.equal(planDeviceExport(tl, { a1: phoneClip }, req).ok, true);
});

test("still images and missing media go to the server", () => {
  const img = { ...phoneClip, mime_type: "image/png", file_name: "a.png" };
  assert.equal(planDeviceExport(timeline([clip("c1", 0, 4, 0)]), { a1: img }, req).ok, false);
  assert.equal(planDeviceExport(timeline([clip("c1", 0, 4, 0)]), {}, req).ok, false);
});

test("the video bitrate follows the source, within bounds", () => {
  // the stuck phone clip: 367 kbps overall -> 1.5x = about 551 kbps
  assert.equal(chooseVideoBitrate([phoneClip]), Math.round((5_415_210 * 8 / 117.9) * 1.5));
  assert.equal(chooseVideoBitrate([{ ...phoneClip, file_size_bytes: 1000 }]), MIN_VIDEO_BITRATE);
  assert.equal(chooseVideoBitrate([{ ...phoneClip, file_size_bytes: 500_000_000 }]), MAX_VIDEO_BITRATE);
  assert.equal(chooseVideoBitrate([{ id: "x" }]), MAX_VIDEO_BITRATE);   // unknown source: safe default
});

test("frames are kept only inside their segment and moved to the export timeline", () => {
  const seg = { assetId: "a1", sourceIn: 5, sourceOut: 9.5, timelineIn: 4 };
  assert.equal(mapFrameTime(seg, 4.96), null);        // before the cut (decoded only to reach it)
  assert.equal(mapFrameTime(seg, 5), 4);
  assert.ok(Math.abs(mapFrameTime(seg, 7.25) - 6.25) < 1e-9);
  assert.equal(mapFrameTime(seg, 9.5), null);         // the out point itself belongs to the next part
});

test("audio packets are kept when most of the packet is inside the segment", () => {
  const seg = { assetId: "a1", sourceIn: 5, sourceOut: 9.5, timelineIn: 4 };
  const d = 1024 / 44100;                               // one AAC packet, about 23 ms
  assert.equal(keepAudioPacket(seg, 5 - d * 0.6, d), false);
  assert.equal(keepAudioPacket(seg, 5 - d * 0.4, d), true);
  assert.equal(keepAudioPacket(seg, 9.5 - d * 0.4, d), false);
  assert.equal(keepAudioPacket(seg, 9.5 - d * 0.6, d), true);
});

test("frames are fitted inside the output without stretching, like the server", () => {
  assert.deepEqual(containRect(664, 1280, 720, 1280), { x: 28, y: 0, w: 664, h: 1280 });
  assert.deepEqual(containRect(1920, 1080, 720, 1280), { x: 0, y: 437, w: 720, h: 406 });   // 405 rounded to even
  assert.deepEqual(containRect(1280, 720, 1280, 720), { x: 0, y: 0, w: 1280, h: 720 });
});

test("a frame rate change goes to the server, the clip's own rate does not", () => {
  const tl = timeline([clip("c1", 0, 4, 0)]);
  assert.equal(planDeviceExport(tl, { a1: phoneClip }, { ...req, fps: 30 }).ok, true);
  assert.equal(planDeviceExport(tl, { a1: { ...phoneClip, fps: 29.97 } }, { ...req, fps: 30 }).ok, true);
  const p = planDeviceExport(tl, { a1: phoneClip }, { ...req, fps: 60 });
  assert.equal(p.ok, false);
  assert.match(p.reason, /frame rate/);
  assert.equal(planDeviceExport(tl, { a1: { ...phoneClip, fps: null } }, { ...req, fps: 60 }).ok, true);   // unknown: keep the clip's rate
});
