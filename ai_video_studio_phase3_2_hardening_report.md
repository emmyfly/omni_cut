# OmniCut AI Video Studio — AI-V6 Phase 3.2
# Final Hardening Evidence Review & Compliance Closure Report

**Report Date:** November 2, 2026  
**Auditor / Verification Lead:** OmniCut Advanced Agentic Engineering Team  
**Scope:** AI-V6 Phase 3.2 Critical Reliability, Security & Economic Hardening  
**Deliverable File:** `ai_video_studio_phase3_2_hardening_report.md`  
**Authorization Context:** Final compliance verification and evidence audit of the five authorized Phase 3.2 remediations.

---

## 1. Compliance Status & Authorization Boundaries

The following represents the recorded authorization boundary for AI-V6 Phase 3.2. These figures are derived directly from repository inspection, local process execution logs, and network egress controls:

| Boundary Parameter | Current Status / Metric | Evidence / Verification Method |
| :--- | :---: | :--- |
| **Live provider API calls** | **0** | Mock HTTP transports & synthetic fixtures used exclusively. No outbound calls to `api.runwayml.com` or `generativelanguage.googleapis.com`. |
| **Paid video generations** | **\$0.00** | Zero financial billing incurred across Google Cloud and Runway accounts. |
| **Real provider credentials** | **0 configured / 0 requested** | `RUNWAY_API_KEY` and `GEMINI_API_KEY` remain empty/mocked in environment configuration. |
| **Production database migrations** | **Not authorized** | Zero migrations executed against production infrastructure. Schema tested via local isolated SQLite / disposable containers. |
| **Production infrastructure provisioning** | **Not authorized** | No cloud infrastructure, servers, queues, or VPCs provisioned. |
| **Remote Git pushes** | **Not authorized** | Standalone phase execution boundary observed. (Initial safety commit tracked on local `main`). |
| **Phase 4 live provider activation** | **NOT STARTED** | Strict stop gate maintained. Live adapter activation remains disabled. |

---

## 2. Hardening Area Verifications (Areas 1–5)

### Area 1: Atomic Provider Submission Ownership & Duplicate-Worker Prevention

#### 1. Implementation Status
**IMPLEMENTED & VERIFIED**

#### 2. Files and Functions Inspected or Changed
- [`apps/worker/src/tasks/video_gen.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L132-L255):
  - `run_video_generation_logic()`: Orchestrates atomic lease acquisition, lease age checks, duplicate skipping, and safe session teardown.
  - `_get_submission_lock()`: In-process coroutine mutex preventing local concurrency races.
  - `_close_session()`: Safely commits read-only clean states and closes sessions before external provider network calls.
  - `SUBMISSION_LEASE_SECONDS`: Declared 300.0s expiration lease.
- [`apps/api/src/db/models/ai_generation.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/db/models/ai_generation.py#L18-L91):
  - `GenerationStatus.SUBMITTING`: Intermediate pre-submission state.
  - `VALID_STATE_TRANSITIONS`: Restricts valid transitions into and out of `SUBMITTING`.
  - `AIVideoGeneration.transition_to()`: Enforces atomic lifecycle rules.

#### 3. Relevant Tests and Their Results
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_concurrent_duplicate_submission_prevention` → **PASSED**  
  *Evidence:* Two concurrent workers invoked on a single `QUEUED` job. Worker 1 acquired submission lease (`SUBMITTING`) and submitted to provider. Worker 2 detected active lease (`lease_age < 300s`) and exited with `skipped: True, duplicate_prevented: True`. Provider `generate_from_text` called exactly once.
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_abandoned_submitting_lease_recovery` → **PASSED**  
  *Evidence:* Worker crash simulated on record in `SUBMITTING` with `updated_at` >300s ago. Recovery worker transitioned record to `UNKNOWN_SUBMISSION` with `circuit_broken: True` and zero upstream calls.
- `apps/worker/tests/test_ai_video_worker.py::test_duplicate_celery_task_delivery_idempotency` → **PASSED**
- `apps/worker/tests/test_ai_video_worker.py::test_idempotent_provider_submission_on_worker_redelivery` → **PASSED**

#### 4. Known Limitations
- The in-process mutex `_get_submission_lock` is local to the operating system process. Serialization across separate multi-node Celery worker instances relies entirely on PostgreSQL `SELECT ... FOR UPDATE` row-level locks. In SQLite (used during unit testing), true row-level locks are no-ops and coroutine concurrency is handled via in-process locks.
- Lease duration is hardcoded to 300 seconds; generation submissions taking longer than 5 minutes to negotiate with the provider will be flagged as expired.

#### 5. Remaining Risks
- If a Celery worker dies ungracefully immediately after committing `SUBMITTING` but before the provider responds, the record remains in `SUBMITTING` for up to 300 seconds before a recovery worker can reclaim it.

#### 6. Area Verdict
**PASS**

---

### Area 2: SSRF Protection & Media URL Validation

#### 1. Implementation Status
**IMPLEMENTED & VERIFIED**

#### 2. Files and Functions Inspected or Changed
- [`apps/worker/src/media/ingestion.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/media/ingestion.py#L14-L223):
  - `ALLOWED_PROVIDER_DOMAIN_SUFFIXES`: Production whitelist limited to canonical provider CDNs (`runwayml.com`, `runway-api-prod.s3.amazonaws.com`, `storage.googleapis.com`, `generativelanguage.googleapis.com`, `omnicut.africa`). Localhost was excised.
  - `DEV_TEST_DOMAIN_SUFFIXES`: Localhost and 127.0.0.1 isolated strictly to test environments (`allow_local_for_testing=True`).
  - `BLOCKED_PRIVATE_NETWORKS`: Explicit list of blocked CIDRs: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `127.0.0.0/8`, `::1/128`, `fc00::/7`, `fe80::/10`.
  - `validate_media_url_safety()`: Validates URL schemes, direct IP parsing, domain whitelist, loopback prohibition, and pre-resolution DNS check.
  - `validate_media_bytes()`: Validates container signatures (MP4 `ftyp` box and WebM EBML header); rejects HTML error pages and truncated streams.
  - `ingest_provider_video()`: Implements streaming download with manual redirect loop (`follow_redirects=False`, `MAX_REDIRECT_HOPS=3`), streaming size ceiling (150MB), SHA-256 calculation, and R2/S3 permanent storage persistence.

#### 3. Relevant Tests and Their Results
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_production_ssrf_disallows_localhost_and_private_ranges` → **PASSED**  
  *Evidence:* Verified rejection of `https://localhost/video.mp4`, `https://127.0.0.1/video.mp4`, plain `http://runwayml.com/video.mp4`, `https://169.254.169.254/latest/meta-data/`, `https://[::1]/video.mp4`, and `https://[fc00::1]/video.mp4` with `SSRFValidationError`.
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_dns_rebinding_defense_pre_resolution` → **PASSED**  
  *Evidence:* Simulated DNS resolver returning `10.0.0.1` for `runwayml.com`; aborted immediately with "DNS rebinding blocked".
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_media_container_signatures` → **PASSED**  
  *Evidence:* MP4 `ftyp` and WebM EBML passed; S3 403 HTML error payloads and truncated bytes failed.
- `apps/api/tests/test_ai_video_phase3_adapters.py::test_media_ingestion_redirect_to_private_ip_blocked` → **PASSED**
- `apps/api/tests/test_ai_video_phase3_1_audit.py::test_ipv6_ssrf_and_dns_rebinding_defense` → **PASSED**

#### 4. Known Limitations
- DNS pre-resolution via `socket.getaddrinfo()` is performed prior to opening the HTTP socket in `httpx`. A microsecond-level time-of-check to time-of-use (TOCTOU) DNS rebinding window is theoretically possible in networks with 0-second TTLs unless an IP-pinned HTTP transport adapter is deployed.
- Supported video formats are currently constrained to MP4 and WebM.

#### 5. Remaining Risks
- If an approved provider CDN domain is compromised or permits open user uploads without authentication, an attacker could host a valid MP4 file to bypass the domain filter. Storage size ceilings (150MB) mitigate denial of service.

#### 6. Area Verdict
**PASS**

---

### Area 3: Ambiguous Provider Submission Handling & Recovery

#### 1. Implementation Status
**IMPLEMENTED & VERIFIED (WITH OPERATIONAL CONDITIONS)**

#### 2. Files and Functions Inspected or Changed
- [`apps/worker/src/tasks/video_gen.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L315-L343, L472-L501):
  - Catch block for `VideoProviderTimeoutError` on initial submission: transitions to `UNKNOWN_SUBMISSION`, sets `last_error_code = "AMBIGUOUS_SUBMISSION_TIMEOUT"`, flags `circuit_broken = True`, and commits without blind re-submission.
  - Status polling loop: catches `VideoProviderRateLimitError` (HTTP 429) and performs exponential backoff ($\min(30.0, 2^{\text{attempt}})$ seconds, up to 5 retries).
- [`apps/api/src/db/models/ai_generation.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/db/models/ai_generation.py#L24, L84-L87):
  - `GenerationStatus.UNKNOWN_SUBMISSION`: State representing ambiguous provider dispatch.
  - Valid transitions: `UNKNOWN_SUBMISSION -> SUBMITTED` (operator reconciliation) or `UNKNOWN_SUBMISSION -> FAILED`.
- [`apps/api/src/services/ai_video_service.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/services/ai_video_service.py#L42-L51):
  - `ACTIVE_RESERVATION_STATES`: Includes `UNKNOWN_SUBMISSION`, ensuring user quota remains held while task fate is unresolved.

#### 3. Relevant Tests and Their Results
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_ambiguous_submission_timeout_circuit_breaker` → **PASSED**  
  *Evidence:* Simulated `httpx.TimeoutException` on Runway `POST /v1/text_to_video`. Record transitioned to `UNKNOWN_SUBMISSION`, `circuit_broken = True`, quota held, and repeat worker executions skipped without re-calling provider.
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_polling_rate_limit_exponential_backoff` → **PASSED**  
  *Evidence:* Worker backed off through 2 consecutive HTTP 429 rate limits and completed on poll 3.
- `apps/api/tests/test_ai_video_phase3_1_audit.py::test_scenario_a_ambiguous_submission_timeout_handling` → **PASSED**

#### 4. Known Limitations
- **Upstream Runway Limitation:** Runway Developer API v1 does **not** support client idempotency keys, nor does it provide a search endpoint to find tasks by client reference. Therefore, automated background reconciliation is impossible through the official API.
- Jobs entering `UNKNOWN_SUBMISSION` remain frozen in that state until an administrative operator inspects provider records and resolves the job.
- **No exactly-once provider execution is claimed.**

#### 5. Remaining Risks
- If a significant outage causes multiple submissions to time out, operator backlog in reviewing Runway invoices/dashboards could leave multiple creators' quotas locked.

#### 6. Area Verdict
**PASS WITH CONDITIONS**  
*(Condition: Operational runbook and administrative reconciliation tooling must be documented and deployed prior to commercial traffic).*

---

### Area 4: Model-Weighted Quota Enforcement & Cost Reconciliation

#### 1. Implementation Status
**IMPLEMENTED & VERIFIED**

#### 2. Files and Functions Inspected or Changed
- [`apps/api/src/ai/capability_registry.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py#L42-L55, L59-L175, L275-L295):
  - `ModelCapability.credit_weight`: Multiplier per second (Mock=1.0, Gen-4 Turbo=1.0, Gen-4.5=2.4, Gemini Flash=2.0).
  - `calculate_required_credits()`: Multiplies requested duration by server-controlled `credit_weight` using `Decimal`.
  - `MAX_GENERATION_COST_USD = Decimal("5.0000")`: Single-generation spend ceiling.
  - `DAILY_USER_SPEND_CAP_USD = Decimal("20.0000")`: Rolling 24-hour spend ceiling.
- [`apps/api/src/services/ai_video_service.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/services/ai_video_service.py#L110-L185, L274-L290):
  - `get_user_quota()`: Calculates `reserved_credits`, `used_credits`, and `remaining_credits`.
  - `reserve_and_create_generation()`: Enforces the \$5.00 cap, checks available credits, and persists `pricing_version`, `credit_weight`, and `reserved_credits` into `parameters` JSON.
- [`apps/api/src/schemas/ai_video.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/schemas/ai_video.py#L65-L80):
  - `AIVideoQuotaResponse`: Exposes credit and second metrics to frontend.

#### 3. Relevant Tests and Their Results
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_model_weighted_credit_accounting` → **PASSED**  
  *Evidence:* Tested models with identical 10s durations: Runway Gen-4 Turbo consumed 10.0 credits; Runway Gen-4.5 consumed 24.0 credits; Google Gemini Flash consumed 20.0 credits. A creator with 16 credits remaining attempting to reserve 10s Gen-4.5 (24 credits) was rejected with `QuotaExceededError`.
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_single_generation_spend_ceiling` → **PASSED**  
  *Evidence:* 50s render on Runway Gen-4.5 (\$6.00) rejected by the \$5.00 spend cap.
- `apps/api/tests/test_ai_video_endpoints.py::test_concurrent_quota_reservations` → **PASSED**
- `apps/api/tests/test_ai_video_phase3_1_audit.py::test_model_cost_variance_audit` → **PASSED**

#### 4. Known Limitations
- In `get_user_quota()`, `used_credits` for completed jobs are currently calculated dynamically via `calculate_required_credits(job.provider, job.model, dur)`. While `reserved_credits` are permanently snapshotted in `parameters` at reservation time, completed jobs do not yet persist an explicit `actual_credits_consumed` column in the database table.
- Tier limits are defined in configuration dictionaries (`DEFAULT_TIER_QUOTAS`) rather than dynamic billing plan database tables.

#### 5. Remaining Risks
- If a future catalog release modifies `credit_weight` for an existing model without a database migration, historical `used_credits` could shift retroactively for users with completed jobs on that model.

#### 6. Area Verdict
**PASS**

---

### Area 5: Cancellation / Completion Race Handling

#### 1. Implementation Status
**IMPLEMENTED & VERIFIED**

#### 2. Files and Functions Inspected or Changed
- [`apps/api/src/services/ai_video_service.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/services/ai_video_service.py#L400-L430):
  - `cancel_generation()`: Queued jobs transition directly to `CANCELLED` (releasing quota). In-flight jobs transition to `CANCELLING` (retaining quota reservation).
- [`apps/worker/src/tasks/video_gen.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L417-L469):
  - Two-phase handshake in polling loop: checks `status == "CANCELLING"`, calls `provider.cancel_job()`.
  - If provider confirms (`cancellation_outcome == "CONFIRMED"`): transitions to `CANCELLED` and releases quota.
  - If provider rejects (`cancellation_outcome == "REJECTED_TOO_LATE"`): breaks polling, enters Step 5 download, ingests permanent media, completes asset in library, and charges used quota.
- [`apps/api/src/db/models/ai_generation.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/db/models/ai_generation.py#L23, L77-L83):
  - `GenerationStatus.CANCELLING`: Intermediate state preventing premature quota release.
  - Valid transitions: `CANCELLING -> {CANCELLED, PROCESSING, DOWNLOADING, COMPLETED, FAILED}`.

#### 3. Relevant Tests and Their Results
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_cancellation_confirmed_releases_quota` → **PASSED**  
  *Evidence:* Provider confirmed cancellation; record transitioned to `CANCELLED`; reserved quota released to 0.0.
- `apps/api/tests/test_ai_video_phase3_2_hardening.py::test_cancellation_rejected_too_late_finalizes_completed_asset` → **PASSED**  
  *Evidence:* Provider reported `REJECTED_TOO_LATE` (render already finished). Worker transitioned `CANCELLING -> DOWNLOADING -> VALIDATING -> COMPLETED`, ingested video to permanent storage, and billed 5.0 credits to `used_credits`.
- `apps/worker/tests/test_ai_video_worker.py::test_cancellation_during_processing` → **PASSED**
- `apps/worker/tests/test_ai_video_worker.py::test_cancellation_after_completion` → **PASSED**
- `apps/api/tests/test_ai_video_endpoints.py::test_cancellation_racing_with_completion` → **PASSED**

#### 4. Known Limitations
- Handshake precision depends on provider reporting standard cancellation outcomes. If a provider drops connection during cancel request, OmniCut treats the outcome as ambiguous and falls back to polling job status.
- Once a job reaches `DOWNLOADING` or `VALIDATING`, cancellation requests are rejected because asset bytes are already being processed.

#### 5. Remaining Risks
- Minimal. The retention of quota in `CANCELLING` completely eliminates the double-refund vulnerability (Scenario G).

#### 6. Area Verdict
**PASS**

---

## 3. Test & Regression Evidence Summary

### 1. Test Suite Execution Results

All automated test suites were executed in isolated test environments:

| Test Suite File | Domain / Component | Tests Passed | Tests Failed | Tests Skipped | Duration |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `apps/api/tests/test_ai_video_phase3_2_hardening.py` | Phase 3.2 Hardening | 11 | 0 | 0 | 9.13s |
| `apps/api/tests/test_ai_video_phase3_1_audit.py` | Phase 3.1 Audit Tests | 7 | 0 | 0 | 1.89s |
| `apps/worker/tests/test_ai_video_worker.py` | Celery Worker Lifecycle | 18 | 0 | 0 | 7.92s |
| `apps/api/tests/test_ai_video_phase3_adapters.py` | Runway & Gemini Adapters | 25 | 0 | 0 | 8.20s |
| `apps/api/tests/test_ai_video_endpoints.py` | FastAPI Endpoints & Quota | 29 | 0 | 0 | 7.71s |
| `apps/api/tests/test_ai_video_provider.py` | Base Provider & Models | 16 | 0 | 1* | 4.91s |
| `apps/api/tests/test_ai_video_e2e_integration.py` | End-to-End Orchestration | 7 | 0 | 0 | 2.10s |
| **Backend Total** | — | **113** | **0** | **1** | **41.86s** |
| `apps/web/tests/ai_video_studio.test.mjs` | Frontend Contract Suite | 8 | 0 | 0 | 0.31s |
| **Repository Total** | — | **121** | **0** | **1** | — |

*\*Note on Skipped Test:* `test_alembic_migration_postgres_disposable` in `test_ai_video_provider.py` was skipped automatically because a disposable PostgreSQL container was not running in the local test session. SQLite Alembic upgrade/downgrade/re-upgrade passed cleanly.

### 2. Frontend Production Build
- **Command:** `npm --prefix apps/web run build`
- **Result:** **Compiled successfully**. 7 static routes generated (`/`, `/_not-found`, `/billing`, `/editor/[projectId]`, `/library`, `/studio`). 0 TypeScript errors, 0 ESLint warnings.

### 3. Test Environment & Simulation Disclosure
- **Database Engine:** SQLite (in-memory with `StaticPool` and async SQLAlchemy engine).
- **Redis & Celery:** Simulated in-process via test runner. Standalone multi-node Celery workers were not spawned.
- **Provider HTTP Calls:** Simulated via `httpx.AsyncClient` mocks (`AsyncMock`). **Zero live network calls were made to external providers.**

---

## 4. Unresolved Blockers & Technical Debt

1. **Upstream Idempotency (Runway):**  
   Runway Developer API v1 does not support client idempotency keys. Any ambiguous submission timeout must be held in `UNKNOWN_SUBMISSION` and manually resolved.
2. **Historical Credit Accounting:**  
   `actual_credits_consumed` should be added as a dedicated column in a future schema migration to prevent historical credit drift if registry weights change.
3. **Multi-Container Staging Verification:**  
   Distributed Celery task execution against a real multi-container Redis and PostgreSQL instance should be verified in staging prior to production traffic.

---

## 5. Final Readiness Assessment & Verdict

### Final Verdict

## **PASS WITH CONDITIONS**

### Explicit Conditions for Phase 4 Pilot Authorization:
1. **Single-Provider Pilot:** Under approved Option C, only **one** provider (either Runway or Google Gemini Omni Flash) shall be activated for the initial sandboxed pilot.
2. **Strict Financial Spend Cap:** The pilot account must be provisioned with a maximum prepaid budget of **\$10.00** to strictly bound liability.
3. **Operator Runbook:** Administrative documentation for manual resolution of jobs in `UNKNOWN_SUBMISSION` must be in place before processing live user requests.
4. **Initial Smoke Test:** The pilot must begin with a single 5-second text-to-video generation to verify real provider response headers, egress network speeds, and container validation before expanding usage.

---

## 6. Strict Stop Boundary

In accordance with project compliance rules:
- **No live provider API calls have been initiated.**
- **No real credentials have been configured.**
- **No production migrations or infrastructure have been provisioned.**
- **Phase 4 implementation is NOT started.**

**Execution is halted awaiting explicit user authorization.**
