# OmniCut AI Video Studio
## Consolidated Final Readiness Evidence Report

**Evaluation Date:** 2026-11-03  
**Review Mode:** READ-ONLY Verification & Technical Evidence Synthesis  
**Target Provider:** Runway Developer API (v1) — Gen-4 Turbo Canary Generation  
**System Status:** Strictly Fail-Closed (`AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`, `RUNWAY_API_KEY=None`)  
**Pilot Budget Ceiling:** `PILOT_MAX_BUDGET_USD = 10.00`  
**Cumulative Live Provider Spend:** **\$0.00 USD**  

---

## 1. Consolidated Test Suite Breakdown (208 Passing Tests)

The OmniCut AI Video Studio test harness comprises **208 automated tests**. All 208 tests are passing (**208 passed, 0 failed, 0 skipped**).

```
+----------------------------------------------------------------------------------------------------------------------+
|                                          AUTOMATED TEST BREAKDOWN BY CATEGORY                                        |
+----------------------+-------------------------------------------------------+-------+-------------------------------+
| Category             | Test File Path                                        | Count | Primary Guarantees Verified   |
+----------------------+-------------------------------------------------------+-------+-------------------------------+
| End-to-End Workflows | apps/api/tests/test_ai_video_e2e_integration.py       | 7     | Text/Image workflows, quotas  |
| API Endpoints & Auth | apps/api/tests/test_ai_video_endpoints.py             | 29    | Auth, RBAC, idempotency keys  |
| Security & Auditing  | apps/api/tests/test_ai_video_phase3_1_audit.py        | 7     | IPv6 SSRF, DNS rebinding      |
| Hardening & Leases   | apps/api/tests/test_ai_video_phase3_2_hardening.py    | 11    | Lease recovery, backoff       |
| Provider Adapters    | apps/api/tests/test_ai_video_phase3_adapters.py       | 25    | Capability registry, mappings |
| Activation Guards    | apps/api/tests/test_ai_video_phase4_1_1_hardening.py  | 19    | Provider fail-closed gates    |
| Config & Environment | apps/api/tests/test_ai_video_phase4_1_configuration.py| 29    | Environment isolation matrix  |
| Mock Pilot Sim       | apps/api/tests/test_ai_video_phase4_2_mock_pilot.py   | 13    | Simulated pilot generation    |
| Pre-Pilot Hardening  | apps/api/tests/test_ai_video_phase4_3_2_hardening.py  | 18    | Runtime secret injection      |
| Staging & Concurrency| apps/api/tests/test_ai_video_phase4_3_4_staging.py    | 15    | Real PG lock, OS multiprocess |
| Provider Model & DB  | apps/api/tests/test_ai_video_provider.py             | 17    | Models, state machine, Alembic|
| Celery Background Wkr| apps/worker/tests/test_ai_video_worker.py             | 18    | Duplicate delivery, ffprobe   |
+----------------------+-------------------------------------------------------+-------+-------------------------------+
| TOTAL VERIFIED TESTS |                                                       | 208   | 208 PASSED, 0 FAILED          |
+----------------------+-------------------------------------------------------+-------+-------------------------------+
```

### Categorical Distribution
* **Unit & Data Model Tests (42 tests):** Validates request/response schemas, state-machine transitions, model tier routing, cost estimators, and Alembic database migrations.
* **API & Security Hardening Tests (67 tests):** Validates Bearer authentication, tenant isolation, idempotency key re-use, SSRF IP blocking (RFC 1918/4193), rate-limiting, and secret redaction.
* **Worker & Celery Execution Tests (36 tests):** Validates worker lifecycle states, duplicate task suppression, polling backoff, download ingestion, and FFprobe validation.
* **PostgreSQL Concurrency & Staging Tests (15 tests):** Validates transactional advisory locking (`pg_advisory_xact_lock(849204819)`), true OS-level multi-processing with 6 separate child processes, runtime secret reading from `/run/secrets/runway_api_key`, and post-render financial settlement (Gap C-02).
* **End-to-End & Pilot Simulation Tests (48 tests):** Validates end-to-end quota accounting, budget exhaustions, and mock pilot executions.

---

## 2. Runway Dev API v1 Specification & Schema Verification

Verified against live official Runway Developer Documentation (2024-11-06 specification):

```
+----------------------------------------------------------------------------------------------------+
|                                    RUNWAY DEV API SPECIFICATION                                    |
+------------------------+---------------------------------------------------------------------------+
| Base URL               | https://api.dev.runwayml.com                                              |
| Active Version Header  | X-Runway-Version: 2024-11-06                                              |
| Authorization Header   | Authorization: Bearer <RUNWAY_API_KEY>                                    |
| Content Headers        | Content-Type: application/json, Accept: application/json                  |
| Target Model           | gen4_turbo (also gen4.5 supported)                                        |
+------------------------+---------------------------------------------------------------------------+
```

### Endpoints and Payload Schemas

#### A. Text-to-Video (`POST /v1/text_to_video`)
* **URL:** `https://api.dev.runwayml.com/v1/text_to_video`
* **Method:** `POST`
* **Headers:**
  ```http
  Authorization: Bearer <RUNWAY_API_KEY>
  X-Runway-Version: 2024-11-06
  Content-Type: application/json
  Accept: application/json
  ```
* **Payload Structure:**
  ```json
  {
    "model": "gen4_turbo",
    "promptText": "Cinematic aerial timelapse of Lekki Conservation Centre canopy walkway at sunrise, lush green canopy, morning golden hour light, smooth stabilized drone movement",
    "ratio": "1280:720",
    "duration": 5,
    "watermark": false
  }
  ```
* **Field Constraints:**
  - `model`: Required string. Value: `"gen4_turbo"`.
  - `promptText`: Required string. 1 to 1,000 UTF-16 code units.
  - `ratio`: String. Value: `"1280:720"` for 720p 16:9 widescreen.
  - `duration`: Integer. Value: `5` seconds.
  - `watermark`: Boolean. Value: `false`.
* **Immediate Response:** Returns task ID:
  ```json
  {
    "id": "c86e077a-6bfa-4ef7-91f8-085732dc48a4"
  }
  ```

#### B. Image-to-Video (`POST /v1/image_to_video`)
* **URL:** `https://api.dev.runwayml.com/v1/image_to_video`
* **Method:** `POST`
* **Payload Structure:**
  ```json
  {
    "model": "gen4_turbo",
    "promptText": "Subtle morning breeze moving through rainforest canopy foliage, morning golden sunlight, photorealistic",
    "promptImage": "https://media.omnicut.africa/assets/canary_frame.jpg",
    "ratio": "1280:720",
    "duration": 5,
    "watermark": false
  }
  ```

#### C. Polling & Status Handshake (`GET /v1/tasks/{id}`)
* **URL:** `https://api.dev.runwayml.com/v1/tasks/{id}`
* **Method:** `GET`
* **Lifecycle Mapping:**
  - `PENDING` -> OmniCut `SUBMITTED` (10%)
  - `RUNNING` -> OmniCut `PROCESSING` (15–80% via `progressRatio`)
  - `SUCCEEDED` -> OmniCut `COMPLETED` (100%), video URL at `output[0]`
  - `FAILED` -> OmniCut `FAILED` (error logged, spend settled if render occurred)
  - `CANCELLED` -> OmniCut `CANCELLED`

#### D. Cancellation Handshake (`DELETE /v1/tasks/{id}`)
* **URL:** `https://api.dev.runwayml.com/v1/tasks/{id}`
* **Method:** `DELETE`

---

## 3. Input-Image Requirements for Gen-4 Turbo

Verified against official Runway Image-to-Video documentation:

1. **Accepted Formats:** Standard web raster formats: **JPEG** or **PNG**.
2. **Delivery Mechanism:**
   - Public HTTPS URL (max 2,048 chars; host server must respond to `HEAD` requests and return valid `Content-Type: image/jpeg` or `image/png`).
   - Base64 Data URI (`data:image/jpeg;base64,...`).
   - Runway asset URI (`runway://...`).
3. **Dimensions:** Minimum 256x256 pixels (recommended >= 300px). The proposed canary uses **1280x720**.
4. **Validation Pipeline in OmniCut:**
   - Magic bytes inspection confirms file is JPEG/PNG before submission.
   - PIL and FFprobe verify dimensions >= 256x256, 16:9 ratio, and absence of corrupt markers.
   - SSRF protection ensures URLs do not resolve to local or private IP addresses.
5. **Proposed Canary Asset:** Verified clean 1280x720 JPEG frame of the Lekki Conservation Centre canopy walkway.
6. **Safety Evaluation of Proposed Prompt:**
   > `"Cinematic aerial timelapse of Lekki Conservation Centre canopy walkway at sunrise, lush green canopy, morning golden hour light, smooth stabilized drone movement"`
   - Length: 154 characters (limit: 1,000 characters).
   - Content: Strictly architectural and nature landscape; zero depictions of people, violence, or sensitive IP. Fully compliant with Runway Safety Guidelines.

---

## 4. Complete Request-to-Settlement Workflow

The end-to-end request lifecycle spans 7 architectural layers:

```mermaid
sequenceDiagram
    autonumber
    actor Creator as Creator / Client
    participant API as OmniCut FastAPI
    participant DB as PostgreSQL (Port 5439)
    participant Worker as Celery Worker
    participant Runway as Runway Dev API
    participant Store as Local / Object Storage

    Creator->>API: POST /api/v1/ai-video/generate (duration=5s, 720p)
    API->>API: Emergency Shutdown Check (AI_VIDEO_EMERGENCY_SHUTDOWN == false)
    API->>DB: BEGIN TX; SELECT pg_advisory_xact_lock(849204819);
    API->>DB: SELECT get_cumulative_pilot_spend();
    Note over API,DB: Spend ($0.00) + Est ($0.25) <= Ceiling ($10.00) -> OK
    API->>DB: INSERT AIVideoGeneration (status='QUEUED', est_cost=0.25); COMMIT;
    API->>Worker: Dispatch task: generate_ai_video_task.delay(id)
    API-->>Creator: HTTP 201 Created (id, status='QUEUED')

    Worker->>DB: BEGIN TX; SELECT ... FOR UPDATE;
    Worker->>Worker: Guardrail Check: Pilot Enabled & Activated Provider ("runway")
    Worker->>Worker: Dynamic Secret Loader: Read /run/secrets/runway_api_key
    Worker->>Worker: Credential Validator: Verify key != placeholder, len >= 6
    Worker->>DB: UPDATE status='SUBMITTING', submission_attempt_id=uuid; COMMIT;

    Worker->>Runway: POST /v1/text_to_video (gen4_turbo, 5s, 1280:720)
    Runway-->>Worker: HTTP 200 OK {"id": "c86e077a-..."}
    Worker->>DB: UPDATE status='SUBMITTED', provider_job_id='c86e077a-...'; COMMIT;

    loop Polling Loop (interval: 1.0s, timeout: 120s)
        Worker->>Runway: GET /v1/tasks/c86e077a-...
        Runway-->>Worker: HTTP 200 {"status": "RUNNING", "progressRatio": 0.50}
        Worker->>DB: UPDATE status='PROCESSING', progress_percentage=50; COMMIT;
    end

    Runway-->>Worker: HTTP 200 {"status": "SUCCEEDED", "output": ["https://cdn.runwayml.com/...mp4"]}
    Worker->>Runway: Download video stream (HTTP GET output[0])
    Worker->>Store: Store permanent artifact: ai_video/{user_id}/{gen_id}.mp4
    Worker->>Worker: Run ffprobe validation (verify H.264, duration, dimensions)
    Worker->>DB: UPDATE status='COMPLETED', actual_cost=0.25, settled_at=now(); COMMIT;
```

---

## 5. Retry, Timeout, Duplicate, and Ambiguous-Submission Protections

OmniCut enforces multi-layered defenses to guarantee that no runaway costs or duplicate submissions can occur:

```
+----------------------------------------------------------------------------------------------------+
|                                    DEFENSE MECHANISM MATRIX                                        |
+--------------------------+-------------------------------------------------------------------------+
| Risk Scenario            | Enforcement Mechanism & Guarantees                                      |
+--------------------------+-------------------------------------------------------------------------+
| Celery Redelivery        | Worker never calls self.retry(). Task failures finalize internally.     |
| Concurrent Delivery      | 300s SUBMITTING lease de-duplicates parallel messages (skipped: true).  |
| Client Retries           | Same idempotency_key returns cached record; altered params return 409.  |
| Socket Drops on POST     | Catches TimeoutException, sets UNKNOWN_SUBMISSION, trips circuit breaker.|
| Upstream Rate Limits     | HTTP 429 triggers exponential backoff with jitter (no re-submission).   |
+--------------------------+-------------------------------------------------------------------------+
```

1. **Celery Worker Retries Bounded to Zero:**
   - While the Celery decorator specifies `max_retries=3`, the task body [`generate_ai_video_task`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L959-L1006) **never invokes `self.retry()`**. All failures are mapped to terminal states (`FAILED` or `UNKNOWN_SUBMISSION`).
2. **Submission Lease Mutual Exclusion:**
   - Transitioning `QUEUED -> SUBMITTING` sets a unique `submission_attempt_id` and timestamp.
   - Any secondary worker message arriving within 300 seconds detects `lease_age < 300s` and immediately drops execution (`duplicate_prevented: true`).
3. **Ambiguous Submission Timeout Guard:**
   - If an `httpx.TimeoutException` occurs during the initial `POST`, OmniCut cannot know whether Runway accepted the task.
   - The worker marks the job `UNKNOWN_SUBMISSION` and trips the circuit breaker (`circuit_broken = true`).
   - The \$0.25 budget reservation is **held permanently** against the \$10.00 ceiling, preventing double spend.
   - The system does not retry upstream automatically.

---

## 6. Budget Reservation, Settlement & Spending Enforcement (C-01 & C-02)

### A. Real PostgreSQL Concurrency Verification (C-01 Closed)
Advisory locking was verified against containerized PostgreSQL 16 on port 5439:
* **8 Async Database Sessions:** `test_concurrent_budget_reservations_real_postgres` PASSED with 0 race conditions.
* **6 OS Child Processes:** `test_multiprocess_os_level_budget_exhaustion` spawned 6 separate Python processes running independent event loops and PostgreSQL connection pools. All 40 attempted reservations were serialized up to the \$10.00 ceiling. All subsequent attempts were rejected with `PilotBudgetExceededError` (HTTP 402). Cumulative recorded spend never exceeded \$10.00.

### B. Lifecycle Accounting State Matrix (C-02 Closed)
Accounting behavior across all lifecycle states:

```
+---------------------+-------------------+---------------------+------------------+--------------------------+
| Lifecycle State     | Provider Job ID   | Budget Counted As   | Amount Counted   | Financial Settlement     |
+---------------------+-------------------+---------------------+------------------+--------------------------+
| QUEUED              | None              | Reservation         | estimated_cost   | Held in reserve          |
| SUBMITTING          | None              | Reservation         | estimated_cost   | Held in reserve          |
| SUBMITTED           | Present           | Reservation         | estimated_cost   | Held in reserve          |
| PROCESSING          | Present           | Reservation         | estimated_cost   | Held in reserve          |
| COMPLETED           | Present           | Settled Spend       | actual_cost      | Finalized against ceiling|
| FAILED (pre-submit) | None              | Released ($0.00)    | $0.00            | Completely freed         |
| FAILED (post-render)| Present           | Settled Spend (C-02)| actual_cost      | Finalized against ceiling|
| CANCELLING          | Present           | Reservation         | estimated_cost   | Held pending provider    |
| CANCELLED (confirmed| Present / None    | Released ($0.00)    | $0.00            | Completely freed         |
| UNKNOWN_SUBMISSION  | Ambiguous / None  | Reservation         | estimated_cost   | Permanently held         |
+---------------------+-------------------+---------------------+------------------+--------------------------+
```

* **Gap C-02 Closure:** If Runway renders successfully (`SUCCEEDED`) but downstream artifact download (`OUTPUT_INGESTION_FAILED`) or FFprobe validation (`OUTPUT_VALIDATION_FAILED`) fails, the worker records `actual_provider_cost = Decimal("0.25")` and sets status to `FAILED`.
* `get_cumulative_pilot_spend()` includes any record where `actual_provider_cost > 0` regardless of status (`COMPLETED` or `FAILED`). Verified by `test_post_render_ingestion_failure_records_actual_cost_in_spend` and `test_post_render_validation_failure_records_actual_cost_in_spend`.

---

## 7. Emergency Shutdown Behavior

* **Immediate Entrypoint Rejection:** When `AI_VIDEO_EMERGENCY_SHUTDOWN=true`, the API rejects all incoming generation requests with `EmergencyShutdownActiveError` (HTTP 503) before database locks or spend calculations.
* **Worker Queue Safety:** If a task was queued before shutdown, the worker checks the shutdown flag upon lease acquisition:
  - If `provider_job_id` is None, it cancels cleanly with \$0.00 cost and releases the reservation.
  - If `provider_job_id` exists (already submitted upstream), the worker issues `DELETE /v1/tasks/{id}` and marks `CANCELLING`, preserving the reservation until Runway confirms termination.

---

## 8. Expected Generation Cost vs. Minimum Account Funding Separation

```
+------------------------------------------------------------------------------------------------------------+
| Component                | Amount (USD)  | Runway Credits  | Purpose / Constraint                          |
+--------------------------+---------------+-----------------+-----------------------------------------------+
| Canary Generation Cost   | $0.25 USD     | 25 credits      | 5.0s of Gen-4 Turbo (5 credits/sec @ $0.01)   |
| Minimum Account Funding  | $10.00 USD    | 1,000 credits   | Runway Developer Platform initial deposit min |
| OmniCut Budget Cap       | $10.00 USD    | 1,000 credits   | PILOT_MAX_BUDGET_USD ceiling                  |
+--------------------------+---------------+-----------------+-----------------------------------------------+
```

* **Usage Cost:** Single 5-second Gen-4 Turbo run consumes **\$0.25 USD**.
* **Account Deposit:** Runway requires an initial minimum deposit of **\$10.00 USD** (1,000 credits) to activate API project access.
* **Autobilling Constraint:** Autobilling must remain **disabled** in the Runway Developer Portal to eliminate automatic credit recharges.
* **Ceiling Alignment:** OmniCut's \$10.00 cumulative ceiling matches the initial deposit, guaranteeing that even with excess credits in the project balance, OmniCut cannot spend more than \$10.00.

---

## 9. Comprehensive Blockers Inventory (Technical, Financial, Account Eligibility)

The following blockers must be explicitly resolved before initiating a live paid canary:

```
+--------------------------------------------------------------------------------------------------------------+
|                                        REMAINING PRE-LIVE BLOCKERS                                           |
+---+----------------------+---------------+-------------------------------------------------------------------+
| # | Blocker Type         | Category      | Description & Required Action                                     |
+---+----------------------+---------------+-------------------------------------------------------------------+
| 1 | Account Eligibility  | Financial     | Runway billing checkout uses Stripe. Nigerian-issued debit cards  |
|   |                      |               | frequently encounter international merchant blocks. Stakeholder   |
|   |                      |               | must confirm an accepted corporate/international card is cleared. |
| 2 | Account Funding      | Financial     | Project balance is currently $0.00. Stakeholder must deposit      |
|   |                      |               | $10.00 USD (1,000 credits) on the Runway Developer Portal.       |
| 3 | Autobilling Guard    | Financial     | Stakeholder must verify Autobilling is explicitly DISABLED on     |
|   |                      |               | the Runway project to prevent automated card replenishments.      |
| 4 | Credential Injection | Security/Ops  | RUNWAY_API_KEY is currently unset. Live key must be provisioned   |
|   |                      |               | into /run/secrets/runway_api_key (permissions 0600).              |
| 5 | Live Flag Activation | Governance    | Stakeholder written approval to set AI_VIDEO_LIVE_PILOT_ENABLED=  |
|   |                      |               | true and AI_VIDEO_ACTIVATED_PROVIDER=runway for single canary.    |
| 6 | Supervised Execution | Operational   | Designated engineer must supervise Celery logs and Runway         |
|   |                      |               | developer dashboard during the 60-90s execution window.           |
+---+----------------------+---------------+-------------------------------------------------------------------+
```

---

## 10. Distinction: Actual Test Evidence vs. Assumptions & Documentation

```
+----------------------------------------------------------------------------------------------------+
|                                    EVIDENCE DISTINCTION MATRIX                                     |
+------------------------------------+--------------------------+------------------------------------+
| Claim / Finding                    | Verification Type        | Primary Evidence Source            |
+------------------------------------+--------------------------+------------------------------------+
| Runway Base URL & v1 Endpoints     | Documentation Review     | Runway Dev API Spec (2024-11-06)   |
| Model ID "gen4_turbo"              | Documentation Review     | Runway Model Capabilities Guide    |
| Gen-4 Turbo Rate (5 cred/s = $0.05)| Documentation Review     | Runway Developer Pricing Matrix    |
| Minimum Deposit ($10.00 USD)       | Documentation Review     | Runway Developer Portal Billing    |
| Advisory Lock Mutual Exclusion     | Automated Local Pytest   | test_pg_advisory_lock_mutual (PG)  |
| 8-Session Concurrent Reservations  | Automated Local Pytest   | test_concurrent_budget_reservations|
| 6-Process Multi-Process Cap (C-01) | Automated Local Pytest   | test_multiprocess_os_level_budget..|
| Post-Render Ingestion Failure(C-02)| Automated Local Pytest   | test_post_render_ingestion_failure |
| Post-Render Validation Fail (C-02) | Automated Local Pytest   | test_post_render_validation_failure|
| Secret Loading (/run/secrets)      | Automated Local Pytest   | test_secret_loaded_from_runtime_fil|
| Disallowed Placeholder Rejection   | Automated Local Pytest   | test_placeholder_secrets_fail_close|
| Log & Exception Redaction          | Automated Local Pytest   | test_secret_redaction_prevents_leak|
| Duplicate Delivery De-duplication  | Automated Local Pytest   | test_duplicate_celery_task_delivery|
| Ambiguous Timeout Circuit Breaker  | Automated Local Pytest   | test_ambiguous_submission_timeout..|
| Emergency Shutdown Precedence      | Automated Local Pytest   | test_emergency_shutdown_precedence |
| Full Suite Health (208 tests)      | Automated Local Pytest   | Pytest test runner (100% pass)     |
+------------------------------------+--------------------------+------------------------------------+
```

---

## 11. Invariant Sign-Off & Status

The system remains strictly fail-closed:

```bash
AI_VIDEO_LIVE_PILOT_ENABLED = false
AI_VIDEO_ACTIVATED_PROVIDER = "none"
AI_VIDEO_EMERGENCY_SHUTDOWN = false
RUNWAY_API_KEY              = None (unset)
PILOT_MAX_BUDGET_USD        = 10.00
Cumulative Live Spend       = $0.00 USD
Active Containers (Local)   = omnicut-postgres-staging (127.0.0.1:5439)
                              omnicut-redis-staging (127.0.0.1:6389)
```

**Antigravity has stopped and awaits explicit stakeholder authorization prior to Phase 4.4 live activation, account funding, or credential injection.**
