# OMNICUT AI VIDEO STUDIO
## AI-V6 PHASE 4.2 — SANDBOX PILOT READINESS REVIEW REPORT

**Document ID:** `OMNICUT-AIV6-PHASE4-2-READINESS-001`  
**Execution Date:** 2026-11-03  
**Auditor / Reviewer:** Antigravity AI Senior Systems & Security Agent  
**Authorization Mode:** READ-ONLY Feasibility & Readiness Review  
**Deliverable File:** `ai_video_studio_phase4_2_readiness_report.md`  
**Overall Feasibility Verdict:** **READY WITH CONDITIONS**  

---

### EXECUTIVE SUMMARY

In accordance with authorization boundaries, a comprehensive **read-only feasibility and readiness review** was conducted for **AI-V6 Phase 4.2: Sandbox Pilot**. The objective is to determine whether the hardened OmniCut repository, safety controls, provider adapters, financial safeguards, and local test harness are technically prepared for isolated pilot simulation, and to catalog all unresolved provider API, billing, and regional constraints.

**Key Findings:**
1. **Sandbox Safety & Isolation:** The sandbox configuration is strictly isolated and fail-closed. Hostname allowlisting (`ALLOWED_SANDBOX_HOSTS`) prevents connections to external or production infrastructure.
2. **Activation Defaults:** Live provider activation flags remain default-disabled (`AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`).
3. **Defense-in-Depth:** The worker-side activation guard independently blocks unauthorized live provider dispatch with terminal `FAILED` status and immediate quota reservation release.
4. **Mock Pipeline:** Offline deterministic mock video generation, duplicate delivery handling, lease crash recovery, and cancellation races are verified (143 unit and integration tests passing).
5. **Local FFmpeg Processing:** FFmpeg v6.1.1 is installed on the host and verified through real timeline rendering tests.
6. **Provider Prerequisites & Regional Blockers:** Neither Google Gemini nor Runway supports client-supplied idempotency keys on video submission endpoints. Furthermore, **Nigeria-specific account registration, domestic bank card eligibility, and foreign exchange limits remain UNVERIFIED**.

---

### 1. READINESS CLASSIFICATION MATRIX

| Review Dimension | Subsystem / Component | Classification | Summary Rationale |
| :--- | :--- | :---: | :--- |
| **Sandbox Isolation** | Configuration & URL Parsing | **READY** | RFC 3986 `urlsplit` validation with strict hostname allowlist (`localhost`, `127.0.0.1`, `::1`, `postgres-sandbox`, `redis-sandbox`, `minio`). Fails closed on deceptive hosts or parameters. |
| **Safety Guardrails** | Provider Activation Flags | **READY** | `AI_VIDEO_LIVE_PILOT_ENABLED` defaults to `False`; `AI_VIDEO_ACTIVATED_PROVIDER` defaults to `"none"`. Mutual exclusion and budget limits enforced. |
| **Worker Defense** | Worker Activation Gating | **READY** | Worker independently evaluates activation flags before submission lease acquisition; terminates live provider requests when pilot is disabled. |
| **Mock Pipeline** | Offline End-to-End Workflow | **READY** | Text-to-video and image-to-video execution through completion, metadata persistence, and media library registration fully verified. |
| **Dependency Isolation** | Postgres, Redis, Storage Sandbox | **READY WITH CONDITIONS** | In-memory SQLite and mock storage pass 100%. Standalone Docker containers (`postgres-sandbox`, `redis-sandbox`, `minio`) are supported by configuration allowlists but have not yet been provisioned. |
| **Economic Safeguards** | Quota, Caps & Killswitch | **READY** | Model-weighted quota reservations, `$5.00` per-generation ceiling, `PILOT_MAX_BUDGET_USD` validation, and emergency shutdown killswitch verified. |
| **Google Gemini Adapter**| Adapter Implementation & Contract | **READY WITH CONDITIONS** | Adapter implemented for `gemini-omni-1.1-flash`; upstream API lacks client idempotency keys, requiring OmniCut client-side deduplication. |
| **Google Gemini Eligibility**| Commercial & Nigeria Account Status | **NOT VERIFIED** | Nigeria is on Google AI Studio country list, but local bank card payment acceptance and monthly FX caps are unverified. |
| **Runway Adapter** | Adapter Implementation & Contract | **READY WITH CONDITIONS** | Adapter implemented for `gen4_turbo` and `gen4.5`; upstream API lacks client idempotency keys; ephemeral S3 URLs expire in 24 hours. |
| **Runway Eligibility** | Commercial & Nigeria Account Status | **NOT VERIFIED** | Runway uses Stripe; Nigerian domestic cards are typically declined without foreign domiciliary accounts. Regional eligibility unverified. |
| **Export Engine** | FFmpeg Local Rendering | **READY** | FFmpeg 6.1.1 verified on host system; test render executed and passed in 3.34s. |

---

### 2. DETAILED PROVIDER READINESS EVALUATION

#### 2.1. Google Gemini Omni Flash (`gemini-omni-1.1-flash`)

| Parameter | Current Finding / Status | Evidence Source |
| :--- | :--- | :--- |
| **Required Configuration** | `GEMINI_API_KEY` (secret), `AI_VIDEO_ACTIVATED_PROVIDER=google`, `AI_VIDEO_LIVE_PILOT_ENABLED=true`. | [`apps/api/src/core/config.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/core/config.py) |
| **Adapter Implementation** | [`GoogleOmniVideoProvider`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/google_omni_provider.py) inherits `BaseAIVideoProvider`. Implements text/image-to-video, polling, cancellation, and cost estimation. | [`apps/api/src/ai/providers/google_omni_provider.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/google_omni_provider.py) |
| **Supported Capabilities** | Text-to-video, image-to-video, synchronized native audio (`AudioCapability.NATIVE_SYNCHRONIZED`), 3–10s clip durations, 360p–4K at 24 FPS. | [`apps/api/src/ai/capability_registry.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py#L86-L107) |
| **API Contract Uncertainties** | Upstream Gemini Interactions API does **not** support client-supplied idempotency keys on interaction creation. Veo 3.1 Preview endpoints were shut down Oct 22, 2026. | Official Google API Docs / Feasibility Report |
| **Pricing Assumptions** | Published rate: $17.50 / 1M output tokens (~5,792 tokens/sec at 720p), equivalent to **~$0.10/second**. Credit weight configured at 2.0x. | [`apps/api/src/ai/capability_registry.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py#L102) |
| **Cancellation & Ambiguity** | Best-effort cancellation via interactions cancel endpoint. Ambiguous submission timeouts trigger `UNKNOWN_SUBMISSION` with circuit-breaking. | [`apps/worker/src/tasks/video_gen.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L432-L460) |
| **Output URL & Ingestion** | Ephemeral pre-signed Google Cloud Storage links (`storage.googleapis.com`) with ~1 hour validity. Ingested via streaming SSRF shield into local storage/R2. | [`apps/worker/src/media/ingestion.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/media/ingestion.py) |
| **Commercial & Data Terms** | Paid tier terms stipulate user data is not used for model training. Commercial exploitation of outputs is permitted. | Google Gemini Paid API Terms |
| **Nigeria Eligibility** | **NOT VERIFIED.** Nigeria is listed in available regions, but accepted payment methods (domiciliary cards vs domestic debit cards) and quota allocation for new accounts remain unconfirmed. | Regional Billing Gap |

---

#### 2.2. Runway Developer API (`gen4_turbo`, `gen4.5`)

| Parameter | Current Finding / Status | Evidence Source |
| :--- | :--- | :--- |
| **Required Configuration** | `RUNWAY_API_KEY` (secret, `rw_...`), `X-Runway-Version: 2024-11-06`, `AI_VIDEO_ACTIVATED_PROVIDER=runway`, `AI_VIDEO_LIVE_PILOT_ENABLED=true`. | [`apps/api/src/core/config.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/core/config.py) |
| **Adapter Implementation** | [`RunwayAIVideoProvider`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py) inherits `BaseAIVideoProvider`. Implements text/image-to-video, polling, cancellation, and error translation. | [`apps/api/src/ai/providers/runway_video_provider.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py) |
| **Supported Capabilities** | Text-to-video, image-to-video, silent video only (`AudioCapability.SILENT_ONLY`), 5s & 10s durations, 16:9, 9:16, 1:1 aspect ratios, 720p/1080p. | [`apps/api/src/ai/capability_registry.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py#L61-L84) |
| **API Contract Uncertainties** | `POST /v1/text_to_video` does **not** accept client idempotency keys. Network timeouts during initial submission cannot be queried by client request ID. | Runway Dev API v1 Reference |
| **Pricing Assumptions** | Published rates: Gen-4 Turbo = **$0.05/sec** (weight 1.0x); Gen-4.5 = **$0.12/sec** (weight 2.4x). Charged at $0.01/credit. | [`apps/api/src/ai/capability_registry.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py#L69,L81) |
| **Cancellation & Ambiguity** | `POST /v1/tasks/{id}/cancel` returns `200 OK`. If video has rendered, returns `REJECTED_TOO_LATE` and OmniCut finalizes/bills asset. Ambiguous POST enters `UNKNOWN_SUBMISSION`. | [`apps/worker/src/tasks/video_gen.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L432) |
| **Output URL & Ingestion** | Ephemeral pre-signed S3 download URLs (`runwayml.com`) valid for 24 hours. OmniCut must stream and validate `ftyp` box before expiration. | [`apps/worker/src/media/ingestion.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/media/ingestion.py) |
| **Commercial & Data Terms** | Terms grant commercial exploitation rights to generated videos. Input prompts and uploaded media not retained for training on paid accounts. | Runway Terms of Service |
| **Nigeria Eligibility** | **NOT VERIFIED.** Runway uses Stripe for billing. Nigerian domestic Naira debit cards are typically rejected. Requires international USD card or virtual foreign payment rail. | Regional Billing Gap |

---

### 3. SANDBOX TEST READINESS (MOCK VALIDATION)

All required test categories were evaluated against the repository code and actual test executions:

1. **Mock Generation Workflow:** **READY**  
   - Evidence: `test_text_to_video_e2e_workflow` in `test_ai_video_e2e_integration.py` passed. Full path from `QUEUED -> SUBMITTING -> SUBMITTED -> PROCESSING -> DOWNLOADING -> VALIDATING -> COMPLETED`.
2. **Duplicate Worker Delivery (Scenario C):** **READY**  
   - Evidence: `test_scenario_c_duplicate_delivery_and_recovery` in `test_ai_video_phase3_1_audit.py` passed. Only one worker instance submits; concurrent worker safely skips without duplicate charges.
3. **Worker Crash & Lease Recovery (>300s):** **READY**  
   - Evidence: `test_worker_lease_expiry_and_crash_recovery` in `test_ai_video_phase3_2_hardening.py` passed. Abandoned leases transition to `UNKNOWN_SUBMISSION` with circuit-breaking.
4. **Ambiguous Submission Timeout (Scenario A):** **READY**  
   - Evidence: `test_ambiguous_submission_timeout_circuit_breaker` in `test_ai_video_phase3_2_hardening.py` passed. Quota reservation is held; blind retries are prevented.
5. **Cancellation / Completion Races (Scenario G):** **READY**  
   - Evidence: `test_cancellation_race_rejected_too_late_bills_actual` in `test_ai_video_phase3_2_hardening.py` passed. Provider `REJECTED_TOO_LATE` delivers asset and bills actual cost.
6. **SSRF & Byte-Signature Validation:** **READY**  
   - Evidence: `test_ipv6_ssrf_and_dns_rebinding_defense` and `test_container_signature_sniffing_validation` passed. Private/loopback IPs blocked; MP4 `ftyp` and WebM EBML required.
7. **Media Library Integration:** **READY**  
   - Evidence: `test_media_library_asset_registration_and_project_binding` passed. Completed generation auto-registers an `Asset` in the user's project library.
8. **FFmpeg Local Rendering:** **READY**  
   - Evidence: `test_real_ffmpeg_rendering_job_execution_and_integrity` in `test_infrastructure_integration.py` executed successfully in 3.34s using host FFmpeg 6.1.1.
9. **Spending Limits & Emergency Shutdown:** **READY**  
   - Evidence: `test_emergency_shutdown_blocks_all_requests` and all 8 state-specific shutdown tests in `test_ai_video_phase4_1_configuration.py` passed.

---

### 4. SANDBOX INFRASTRUCTURE DEPENDENCIES

The test harness currently operates using in-memory SQLite and local storage fallback:

| Dependency | Current Test State | Sandbox Target Architecture | Isolation Safety Assessment |
| :--- | :--- | :--- | :--- |
| **Database** | In-memory SQLite (`aiosqlite`) | Isolated container: `postgres-sandbox` | **SAFE**: Target is in `ALLOWED_SANDBOX_HOSTS`. Any attempt to target production (`prod-db`) fails closed. |
| **Task Queue** | Synchronous test execution / in-memory | Isolated container: `redis-sandbox` | **SAFE**: Target is in `ALLOWED_SANDBOX_HOSTS`. Production Redis URLs fail closed. |
| **Object Storage** | Local filesystem fallback (`./data/uploads`) | Isolated MinIO container (`minio`) | **SAFE**: Target is in `ALLOWED_SANDBOX_HOSTS`. Production S3 bucket names fail closed. |

*Note: In accordance with prohibitions, no external Docker containers or cloud services were provisioned during this review.*

---

### 5. VERIFIED TEST EXECUTION EVIDENCE

The following verification commands were executed to substantiate this review:

```bash
# 1. Focused Phase 4.1.1 Security Hardening Suite
./.venv/bin/pytest apps/api/tests/test_ai_video_phase4_1_1_hardening.py -v
# Output: 19 passed in 4.23s (Exit Code: 0)

# 2. Phase 4.1 Configuration & Isolation Suite
./.venv/bin/pytest apps/api/tests/test_ai_video_phase4_1_configuration.py -v
# Output: 29 passed in 6.32s (Exit Code: 0)

# 3. Complete AI Video Studio Regression Suite
./.venv/bin/pytest apps/api/tests/test_ai_video_*.py -v
# Output: 143 passed, 1 skipped in 50.04s (Exit Code: 0)

# 4. Real FFmpeg Timeline Rendering Execution
./.venv/bin/pytest apps/api/tests/test_infrastructure_integration.py -k "test_real_ffmpeg" -v
# Output: 1 passed, 5 deselected in 3.34s (Exit Code: 0)

# 5. Frontend Web Application Build
cd apps/web && npm run build
# Output: 7/7 static pages compiled successfully (Exit Code: 0)
```

---

### 6. UNRESOLVED RISKS & PREREQUISITES FOR LIVE PILOT

1. **Provider Account & Card Settlement (Blocker for Live Egress):**  
   Neither Runway nor Google Gemini has been tested with domestic Nigerian corporate banking cards. OmniCut must verify whether a USD domiciliary card or virtual corporate card is required to prevent account suspension.
2. **Missing Upstream Idempotency (Technical Risk):**  
   Because neither Runway nor Google accepts client idempotency keys, a network timeout during `POST /v1/text_to_video` or `interactions.create` leaves submission status ambiguous. The circuit-breaker mechanism successfully holds quota and prevents duplicate billing, but administrative or automated reconciliation against provider dashboards is required to resolve such jobs.
3. **Budget Ceiling Approval Gate:**  
   `PILOT_MAX_BUDGET_USD` is defaulted to `$10.00`. An explicit approval gate must define the exact spending ceiling before live credentials are added.

---

### 7. RECOMMENDED NEXT STEP

1. **Phase 4.2 Scope Recommendation:**  
   Proceed with **Phase 4.2 Mock Pilot Simulation** using isolated sandbox containers (`postgres-sandbox`, `redis-sandbox`, `minio`) and the deterministic `MockAIVideoProvider`. Validate full asynchronous worker queuing, Celery worker concurrency, and frontend Studio UX without live provider credentials.
2. **Prerequisite for Phase 4.3 (Live Single-Provider Activation):**  
   Resolve the Nigeria payment eligibility question and obtain explicit user authorization for a specific provider (Google Gemini or Runway) and budget cap before provisioning live credentials.

---

### 8. FINAL READINESS VERDICT

```
================================================================================
FINAL VERDICT: READY WITH CONDITIONS
================================================================================
- Sandbox Configuration Isolation:      READY (FAIL-CLOSED)
- Live Provider Activation Flags:        READY (DISABLED BY DEFAULT)
- Worker Activation Guard:              READY (ENFORCED)
- Mock End-to-End Workflow:             READY (VERIFIED)
- Financial & Emergency Safeguards:     READY (VERIFIED)
- FFmpeg Local Export:                  READY (VERIFIED)
- Live Provider Upstream Contracts:      READY WITH CONDITIONS (NO IDEMPOTENCY)
- Nigeria Billing & Card Eligibility:   NOT VERIFIED (EXTERNAL BLOCKER)
================================================================================
```

**STOP CONDITION APPLIED:**  
This report concludes the Phase 4.2 Sandbox Pilot Readiness Review. No code was modified, no credentials were created or configured, and no live provider API calls were made. Awaiting explicit user authorization before proceeding.

