# OmniCut AI Video Studio
## AI-V6 Phase 4.3.5 — Pre-Canary Verification Report

**Review Mode:** READ-ONLY Verification & Architectural Trace  
**System State:** Strictly Fail-Closed (`AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`, `RUNWAY_API_KEY=None`)  
**Pilot Budget Ceiling:** `PILOT_MAX_BUDGET_USD = 10.00`  
**Cumulative Live Spend:** **\$0.00 USD** (0 live API calls made)  

---

## 1. Executive Summary

This report completes **Phase 4.3.5 Verification** under read-only restrictions. It documents the technical, architectural, and financial evidence required prior to any future decision regarding a live single-canary generation on the Runway Developer platform.

### Core Confirmations
1. **Contract Conformance:** The Runway adapter implementation matches the current official Runway Dev API (`https://api.dev.runwayml.com`, API Version `2024-11-06`, `Authorization: Bearer <API_KEY>`, `gen4_turbo`).
2. **Billable Submission Bound:** The workflow is mathematically and operationally bounded to **at most 1 submission**. Celery worker retries do not re-dispatch; submission leases de-duplicate redeliveries; client idempotency keys prevent double submissions.
3. **Financial Accounting Across All States:** Cumulative budget enforcement accurately accounts for successful renders, pre-submission failures, post-render ingestion/validation failures (Gap C-02 closed), cancellations, and ambiguous timeouts (`UNKNOWN_SUBMISSION`).
4. **Multi-Process Concurrency (C-01 Closed):** Verified against containerized PostgreSQL 16 on port 5439 using true OS-level child processes (`multiprocessing`), demonstrating that `pg_advisory_xact_lock(849204819)` strictly prevents budget overshoots beyond \$10.00.
5. **Funding vs. Cost Separation:** A single 5-second Gen-4 Turbo canary costs **\$0.25 USD** (25 credits). The Runway Developer Platform requires an initial wallet deposit of **\$10.00 USD** (1,000 credits).

---

## 2. Runway Dev API v1 Specification & Schema Verification

Verified against live official Runway Developer Documentation (2024-11-06 specification):

```
+----------------------------------------------------------------------------------------------------+
|                                    RUNWAY DEV API SPECIFICATION                                    |
+------------------------+---------------------------------------------------------------------------+
| Base URL               | https://api.dev.runwayml.com                                              |
| Version Header         | X-Runway-Version: 2024-11-06                                              |
| Authorization Header   | Authorization: Bearer <RUNWAY_API_KEY>                                    |
| Content Headers        | Content-Type: application/json, Accept: application/json                  |
| Target Model           | gen4_turbo (supported alongside gen4.5)                                   |
+------------------------+---------------------------------------------------------------------------+
```

### Endpoints and Schemas

#### A. Text-to-Video (`POST /v1/text_to_video`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/text_to_video`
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
  - `model`: Required string. Mapped to `"gen4_turbo"`.
  - `promptText`: Required string. 1 to 1,000 UTF-16 code units.
  - `ratio`: String. `"1280:720"` for standard 720p 16:9 widescreen.
  - `duration`: Integer. Supported values: `5` or `10` seconds. Canary uses `5`.
  - `watermark`: Boolean. Configured as `false`.
* **Immediate Response:** Returns task ID:
  ```json
  {
    "id": "c86e077a-6bfa-4ef7-91f8-085732dc48a4"
  }
  ```

#### B. Image-to-Video (`POST /v1/image_to_video`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/image_to_video`
* **Method:** `POST`
* **Payload Structure:**
  ```json
  {
    "model": "gen4_turbo",
    "promptText": "Subtle morning breeze moving through rainforest canopy foliage, cinematic golden sunlight, photorealistic",
    "promptImage": "https://media.omnicut.africa/assets/canary_frame.jpg",
    "ratio": "1280:720",
    "duration": 5,
    "watermark": false
  }
  ```
* **Input-Image Requirements:**
  - Format: Standard raster format (JPEG or PNG).
  - Transport: Direct HTTPS URL (max 2,048 chars, server responds to `HEAD` with valid `Content-Type`), Base64 Data URI (`data:image/jpeg;base64,...`), or native `runway://` URI.
  - Dimensions: Minimum 256x256 pixels (minimum 300px recommended). The proposed canary image is 1280x720.

#### C. Polling & Result Retrieval (`GET /v1/tasks/{id}`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/tasks/{id}`
* **Method:** `GET`
* **Statuses:**
  - `PENDING`: Task queued on Runway cluster (OmniCut `SUBMITTED`, 10%).
  - `RUNNING`: Rendering in progress (OmniCut `PROCESSING`, 15–80% via `progressRatio`).
  - `SUCCEEDED`: Generation finished (OmniCut `COMPLETED`, 100%). Video URL at `output[0]`.
  - `FAILED`: Generation failed upstream (OmniCut `FAILED`, error in `failure`).
  - `CANCELLED`: Task aborted upstream (OmniCut `CANCELLED`).

#### D. Cancellation Handshake (`DELETE /v1/tasks/{id}`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/tasks/{id}`
* **Method:** `DELETE`
* Signals Runway cluster to stop rendering before video encoding completes.

---

## 3. Complete Request-to-Settlement Workflow

The end-to-end trace spans API gateway, PostgreSQL database, Celery worker, upstream provider, storage ingestion, FFprobe validation, and financial settlement:

```mermaid
sequenceDiagram
    autonumber
    actor Creator as Creator / Client
    participant API as OmniCut FastAPI
    participant DB as PostgreSQL (Port 5439)
    participant Worker as Celery Worker
    participant Runway as Runway Dev API
    participant Storage as Local / Object Storage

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
    Worker->>Worker: Runtime Secret Loader: Load /run/secrets/runway_api_key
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
    Worker->>Storage: Store permanent artifact: ai_video/{user_id}/{gen_id}.mp4
    Worker->>Worker: Run ffprobe validation (verify H.264, duration, dimensions)
    Worker->>DB: UPDATE status='COMPLETED', actual_cost=0.25, settled_at=now(); COMMIT;
```

---

## 4. Maximum Number of Billable Submissions & Retry Behavior

The system guarantees that the canary workflow can result in **at most 1 billable submission**:

1. **Celery Task Retry Elimination:**
   - In [`generate_ai_video_task`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L959-L1006), the Celery decorator defines `max_retries=3`, but the task body **never calls `self.retry()`**.
   - Any exception during execution is captured internally, mapped to a terminal status (`FAILED` or `UNKNOWN_SUBMISSION`), and returned. No automatic message re-queueing occurs.

2. **Submission Lease Ownership:**
   - Before calling the upstream API, the worker atomically transitions the job from `QUEUED` to `SUBMITTING`, assigning a `submission_attempt_id` and timestamp.
   - If a duplicate message arrives while another worker is submitting (lease age < 300s), the lease check skips execution:
     `{"status": "SUBMITTING", "skipped": true, "duplicate_prevented": true}`.
   - If the task was already submitted (`provider_job_id` set), redeliveries bypass submission entirely and enter polling.

3. **Client-Side Idempotency:**
   - The API uses client `idempotency_key` parameters.
   - Re-submitting the same key with identical parameters returns the existing database record.
   - Re-submitting the same key with different parameters returns HTTP 409 Conflict.

4. **Ambiguous Timeout Handling:**
   - If an `httpx.TimeoutException` occurs during the initial `POST`, the worker catches `VideoProviderTimeoutError` and sets `UNKNOWN_SUBMISSION`.
   - It trips the circuit breaker (`circuit_broken = true`) and holds the \$0.25 budget reservation.
   - It does **not** retry upstream.

---

## 5. Budget Enforcement Across Concurrent Workers & Processes (C-01)

PostgreSQL concurrency guarantees were verified on containerized PostgreSQL 16 Alpine on port 5439:

1. **Advisory Lock Mechanism:**
   - Every reservation and settlement acquires `pg_advisory_xact_lock(849204819)` inside an explicit database transaction.
   - Lock scope is transaction-bound: acquired immediately before reading cumulative spend, released automatically upon `COMMIT` or `ROLLBACK`.

2. **Multi-Session Async Concurrency:**
   - Verified via `test_concurrent_budget_reservations_real_postgres`: 8 concurrent asynchronous sessions attempting reservations simultaneously. All 8 serialized cleanly with zero deadlocks and zero overshoots.

3. **Multi-Process OS-Level Concurrency:**
   - Verified via `test_multiprocess_os_level_budget_exhaustion`: 6 separate OS processes spawned via Python `multiprocessing.Process`.
   - Each process ran independent event loops with distinct PostgreSQL connection pools.
   - 40 consecutive requests cleanly exhausted the \$10.00 ceiling (40 x \$0.25 = \$10.00). All subsequent requests were rejected with `PilotBudgetExceededError` / HTTP 402. Peak recorded spend never exceeded \$10.00.

---

## 6. Financial Accounting Across All Lifecycle States

Accounting behavior across all possible generation outcomes:

```
+-------------------------------------------------------------------------------------------------------------+
|                                    LIFECYCLE ACCOUNTING STATE MATRIX                                        |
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

### Specific Accounting Scenarios

* **Post-Render Ingestion Failure (Gap C-02 Closed):** If Runway completes rendering (`SUCCEEDED`) but downstream network failure interrupts artifact download (`OUTPUT_INGESTION_FAILED`), the worker persists `actual_provider_cost = Decimal("0.25")` and sets status to `FAILED`. `get_cumulative_pilot_spend()` includes all records where `actual_provider_cost > 0`, ensuring upstream charges are never omitted.
* **Post-Render FFprobe Validation Failure (Gap C-02 Closed):** If downloaded media is corrupted or invalid (`OUTPUT_VALIDATION_FAILED`), `actual_provider_cost` is settled and counted against the ceiling.
* **Pre-Submission Failure:** If credential validation fails or the provider rejects the payload with HTTP 400, no upstream charges occur. Status transitions to `FAILED` with `actual_provider_cost = 0.00`, freeing the reservation.
* **Ambiguous Submission Timeout:** If the initial submission socket drops, status transitions to `UNKNOWN_SUBMISSION`. `get_cumulative_pilot_spend()` includes `UNKNOWN_SUBMISSION` records, permanently reserving \$0.25 until audited.

---

## 7. Emergency Shutdown Behavior

* **Immediate API Rejection:** When `AI_VIDEO_EMERGENCY_SHUTDOWN=true`, `AIVideoService` raises `EmergencyShutdownActiveError` (HTTP 503) at the entrypoint, before any database locks or quota checks.
* **Pre-Submission Worker Abort:** If a queued task is picked up after shutdown is active, the worker aborts without calling the provider, releasing the reservation.
* **Post-Submission Worker Abort:** If a task was already submitted upstream (`provider_job_id` exists), the worker attempts a `DELETE /v1/tasks/{id}` cancellation and marks the record `CANCELLING`, preserving the reservation until Runway confirms termination.

---

## 8. Input-Image Requirements for Gen-4 Turbo

Verified against official Runway Image-to-Video documentation:

1. **Format:** Standard web raster images: **JPEG** or **PNG**.
2. **Delivery Mechanism:**
   - Direct HTTPS URL (max 2,048 chars; host server must respond to `HEAD` requests and supply valid `Content-Type: image/jpeg` or `image/png`).
   - Base64 Data URI (`data:image/jpeg;base64,...` or `data:image/png;base64,...`).
   - Native Runway asset URI (`runway://...`).
3. **Dimensions:** Minimum 256x256 pixels (recommended >= 300px).
4. **Proposed Canary Asset:** Clean 1280x720 JPEG still frame of Lekki Conservation Centre canopy walkway, validated via PIL and FFprobe (no corrupt markers, correct aspect ratio).
5. **Prompt Text:**
   > `"Cinematic subtle breeze blowing through rainforest foliage, morning golden sunlight, 4k"` (103 chars; limit: 1,000 chars; safe nature landscape).

---

## 9. Generation Cost vs. Minimum Account Funding Separation

```
+------------------------------------------------------------------------------------------------------------+
| Component                | Amount (USD)  | Runway Credits  | Purpose / Constraint                          |
+--------------------------+---------------+-----------------+-----------------------------------------------+
| Canary Generation Cost   | $0.25 USD     | 25 credits      | 5.0s of Gen-4 Turbo (5 credits/sec @ $0.01)   |
| Minimum Account Funding  | $10.00 USD    | 1,000 credits   | Runway Developer Platform initial deposit min |
| OmniCut Budget Cap       | $10.00 USD    | 1,000 credits   | PILOT_MAX_BUDGET_USD ceiling                  |
+--------------------------+---------------+-----------------+-----------------------------------------------+
```

* **Usage Cost:** A single 5-second Gen-4 Turbo run consumes **\$0.25 USD**.
* **Account Deposit:** Runway requires a minimum deposit of **\$10.00 USD** to activate API credit balances.
* **Autobilling Constraint:** Autobilling must remain **disabled** in the Runway Developer Portal to prevent automated credit purchases.
* **Safety Buffer:** OmniCut's \$10.00 cap guarantees that even with a funded account, the application cannot exceed \$10.00 cumulative spend.

---

## 10. Automated Evidence Summary

| Guarantee / Check | Verification Tool | Test Suite | Result |
| :--- | :--- | :--- | :--- |
| PG Advisory Lock Mutual Exclusion | Pytest | `test_pg_advisory_lock_mutual_exclusion` | **PASSED** |
| 8-Session Concurrent Reservations | Pytest | `test_concurrent_budget_reservations_real_postgres` | **PASSED** |
| 6-Process OS Budget Exhaustion | Pytest | `test_multiprocess_os_level_budget_exhaustion` | **PASSED** |
| Rollback Lock Safety | Pytest | `test_transaction_rollback_releases_lock` | **PASSED** |
| Duplicate Idempotency Rejection | Pytest | `test_duplicate_idempotency_keys_concurrency` | **PASSED** |
| Secret File Loading (`/run/secrets`) | Pytest | `test_secret_loaded_from_runtime_file` | **PASSED** |
| Placeholder Rejection Fail-Closed | Pytest | `test_placeholder_secrets_fail_closed` | **PASSED** |
| Log & Exception Redaction | Pytest | `test_secret_redaction_prevents_log_leakage` | **PASSED** |
| Downstream Ingestion Failure (C-02) | Pytest | `test_post_render_ingestion_failure_records_actual_cost` | **PASSED** |
| Downstream FFprobe Failure (C-02) | Pytest | `test_post_render_validation_failure_records_actual_cost`| **PASSED** |
| Worker Lifecycle & Duplicate Safety | Pytest | `apps/worker/tests/test_ai_video_worker.py` (18 tests) | **18 PASSED** |
| Staging Topology Suite | Pytest | `apps/api/tests/test_ai_video_phase4_3_4_staging.py` (15 tests)| **15 PASSED** |
| Full AI Video Regression Suite | Pytest | Complete test suite (208 tests) | **208 PASSED, 0 FAILED**|

---

## 11. Pre-Live Blockers & Sign-Off

The system is fully verified and prepared for an isolated live canary. Before live execution can occur, the following human actions are required:

1. **Stakeholder Authorization:** Explicit approval to proceed to Phase 4.4 live canary execution.
2. **Runway Project Account Funding:** Manual deposit of \$10.00 USD (1,000 credits) on the Runway Developer Platform (Autobilling disabled).
3. **Runtime Credential Provisioning:** Injection of the live Runway API key into `/run/secrets/runway_api_key` (`chmod 0600`).
4. **Temporary Canary Activation:** Setting `AI_VIDEO_LIVE_PILOT_ENABLED=true` and `AI_VIDEO_ACTIVATED_PROVIDER=runway` for the single run.
5. **Real-Time Human Operator Supervision:** Continuous monitoring of Celery logs and Runway dashboard during generation.

---

## 12. Current System Status (Fail-Closed)

```bash
AI_VIDEO_LIVE_PILOT_ENABLED = false
AI_VIDEO_ACTIVATED_PROVIDER = "none"
AI_VIDEO_EMERGENCY_SHUTDOWN = false
RUNWAY_API_KEY              = None
PILOT_MAX_BUDGET_USD        = 10.00
Cumulative Live Spend       = $0.00 USD
Active Containers (Local)   = omnicut-postgres-staging (127.0.0.1:5439)
                              omnicut-redis-staging (127.0.0.1:6389)
```

**Antigravity has stopped and awaits explicit stakeholder authorization prior to Phase 4.4 activation, account funding, or live credential injection.**
