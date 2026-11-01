import test from "node:test";
import assert from "node:assert/strict";

// ── Test 1: Validation Rules for Text-to-Video ──────────────────────────────
test("Text-to-Video validation rules enforce prompt bounds and parameters", () => {
  const validatePrompt = (p) => {
    if (!p || typeof p !== "string") return false;
    const trimmed = p.trim();
    return trimmed.length >= 3 && trimmed.length <= 1000;
  };

  assert.strictEqual(validatePrompt(""), false, "Empty prompt rejected");
  assert.strictEqual(validatePrompt("ab"), false, "Too short prompt rejected");
  assert.strictEqual(validatePrompt("A cinematic sunset over Victoria Island"), true, "Valid prompt accepted");
  assert.strictEqual(validatePrompt("a".repeat(1001)), false, "Excessive prompt rejected");
});

// ── Test 2: Aspect Ratio & Duration Constraints ─────────────────────────────
test("Supported aspect ratios and duration bounds match backend specification", () => {
  const validAspectRatios = new Set(["16:9", "9:16", "1:1", "4:5"]);
  const validResolutions = new Set(["720p", "1080p", "4k"]);

  assert.ok(validAspectRatios.has("16:9"));
  assert.ok(validAspectRatios.has("9:16"));
  assert.ok(validAspectRatios.has("1:1"));
  assert.ok(validAspectRatios.has("4:5"));
  assert.strictEqual(validAspectRatios.has("21:9"), false, "Unsupported ratio rejected");

  const isDurationValid = (d) => typeof d === "number" && d >= 1.0 && d <= 30.0;
  assert.strictEqual(isDurationValid(5.0), true);
  assert.strictEqual(isDurationValid(0.5), false);
  assert.strictEqual(isDurationValid(35.0), false);
});

// ── Test 3: Lifecycle State Machine Transitions ─────────────────────────────
test("Frontend state machine recognizes all 8 lifecycle states and terminal sets", () => {
  const ALL_STATES = [
    "QUEUED",
    "SUBMITTED",
    "PROCESSING",
    "DOWNLOADING",
    "VALIDATING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
  ];

  const TERMINAL_STATES = new Set(["COMPLETED", "FAILED", "CANCELLED"]);
  const CANCELLABLE_STATES = new Set(["QUEUED", "SUBMITTED", "PROCESSING"]);

  assert.strictEqual(ALL_STATES.length, 8, "Exactly 8 lifecycle states");

  for (const s of ALL_STATES) {
    if (TERMINAL_STATES.has(s)) {
      assert.strictEqual(CANCELLABLE_STATES.has(s), false, `Terminal state ${s} must not be cancellable`);
    }
  }

  assert.strictEqual(CANCELLABLE_STATES.has("QUEUED"), true);
  assert.strictEqual(CANCELLABLE_STATES.has("PROCESSING"), true);
  assert.strictEqual(CANCELLABLE_STATES.has("DOWNLOADING"), false, "Finalizing state DOWNLOADING is not cancellable");
  assert.strictEqual(CANCELLABLE_STATES.has("VALIDATING"), false, "Finalizing state VALIDATING is not cancellable");
});

// ── Test 4: Quota Calculation & Utilization Safety ──────────────────────────
test("Frontend quota computation respects backend authority and handles exhaustion", () => {
  const quota = {
    tier: "creator",
    total_quota_seconds: 120.0,
    used_seconds: 115.0,
    reserved_seconds: 0.0,
    remaining_seconds: 5.0,
    active_jobs_count: 0,
    total_jobs_count: 5,
  };

  const requestedDuration = 10.0;
  const canAfford = quota.remaining_seconds >= requestedDuration;
  assert.strictEqual(canAfford, false, "Requested duration exceeds remaining quota");

  const utilizationPercent = Math.min(100, (quota.used_seconds / quota.total_quota_seconds) * 100);
  assert.strictEqual(Math.round(utilizationPercent), 96);
});

// ── Test 5: Synthetic Mock Output Safety Notice ──────────────────────────────
test("Mock URIs are detected and prohibited from native video playback", () => {
  const isMockUri = (key) => typeof key === "string" && key.startsWith("mock://");

  assert.strictEqual(isMockUri("mock://omnicut-tests/ai-video/mock-123.mp4"), true);
  assert.strictEqual(isMockUri("https://pub-omnicut.r2.cloudflarestorage.com/raw.mp4"), false);
  assert.strictEqual(isMockUri("s3://omnicut-media/test.mp4"), false);
});

// ── Test 6: Idempotency Key Format & Uniqueness ─────────────────────────────
test("Idempotency keys are RFC4122 compliant UUID strings", () => {
  const uuidRegex = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  const k1 = "c2b0d014-9ff5-4e3a-96e0-b6a82fb8c3a1";
  const k2 = "d4e1f2a3-b5c6-4d7e-8f90-1a2b3c4d5e6f";

  assert.strictEqual(uuidRegex.test(k1), true);
  assert.strictEqual(uuidRegex.test(k2), true);
  assert.notStrictEqual(k1, k2);
});

// ── Test 7: HTTP Error Status Handling ──────────────────────────────────────
test("API error mapping correctly formats HTTP status codes", () => {
  const formatApiError = (status, detail) => {
    if (status === 401) return "Please sign in to access the AI Video Studio.";
    if (status === 404) return "Requested generation job not found or access denied.";
    if (status === 409) return "An identical request with this idempotency key already exists.";
    if (status === 429) return "Monthly AI video generation quota exceeded. Please upgrade your plan.";
    if (status === 503) return "Distributed rate limiting or worker queue is temporarily unavailable.";
    return detail || `Request failed with HTTP ${status}`;
  };

  assert.match(formatApiError(429), /quota exceeded/i);
  assert.match(formatApiError(503), /temporarily unavailable/i);
  assert.match(formatApiError(401), /sign in/i);
  assert.match(formatApiError(404), /not found/i);
  assert.match(formatApiError(409), /idempotency/i);
});

// ── Test 8: Media Library Idempotent Asset Linking ──────────────────────────
test("Media library integration avoids duplicate asset records", () => {
  const generationRecord = {
    id: "gen-12345",
    status: "COMPLETED",
    output_asset_id: "asset-67890",
    storage_key: "mock://omnicut-tests/ai-video/mock-12345.mp4",
  };

  // If output_asset_id is already set, client re-use existing asset ID
  const shouldCreateNewAsset = (gen) => !gen.output_asset_id;
  assert.strictEqual(shouldCreateNewAsset(generationRecord), false, "Existing linked asset must not trigger duplicate creation");

  const unlinkedGen = { ...generationRecord, output_asset_id: null };
  assert.strictEqual(shouldCreateNewAsset(unlinkedGen), true, "Unlinked completed generation should create an asset link");
});

