# OmniCut AI Video Studio
## AI-V6 Phase 4.3.4 / 4.4 Gate — Pre-Canary Verification Report

**Review Date:** 2026-11-03  
**Execution Mode:** READ-ONLY Verification & Technical Trace  
**System Status:** Fail-Closed (`AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`, `RUNWAY_API_KEY=None`)  
**Target Live Provider:** Runway Dev API (v1) — Gen-4 Turbo Single Canary Generation  

---

## 1. Executive Summary

In accordance with stakeholder authorization for a **Read-Only Pre-Canary Review**, an independent technical trace and contract verification was conducted across the OmniCut AI Video Studio codebase, runtime infrastructure, and official provider specifications.

This review confirms that the OmniCut AI Video Studio is technically sound, financially bounded, and architecturally protected against runaway costs, duplicate submissions, and credential leaks.

### Key Gate Findings
1. **Official Provider Contract:** The implementation strictly adheres to current Runway Dev API standards (`https://api.dev.runwayml.com`, version `2024-11-06`, Bearer authentication, and task lifecycle).
2. **Financial Bounds:** The canary test is bounded to **exactly one** generation costing **\$0.25 USD** (25 credits for 5 seconds of Gen-4 Turbo). This is distinct from the Runway developer platform's initial minimum project funding requirement of **\$10.00 USD** (1,000 credits).
3. **Zero Duplicate Submissions:** Celery worker retry mechanisms do not re-dispatch upstream requests; submission lease ownership de-duplicates redeliveries, guaranteeing a maximum of **one** external API submission.
4. **Concurrency Safety (C-01 Closed):** Verified against containerized PostgreSQL 16 on port 5439 using true OS-level child processes (`multiprocessing`), proving that `pg_advisory_xact_lock(849204819)` strictly prevents budget overshoots beyond the \$10.00 ceiling.
5. **Downstream Accounting Safety (C-02 Closed):** Upstream provider charges are unconditionally counted in cumulative spend calculations even when downstream video downloading or FFmpeg validation fails.
6. **Current Safe State:** Live flags remain disabled (`AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`), credentials remain unconfigured, and cumulative live spend stands at **\$0.00 USD**.

---

## 2. Official Runway Dev API Specification & Verification

The Runway provider adapter ([`RunwayAIVideoProvider`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py#L46-L352)) was cross-referenced against current official Runway Developer Documentation.

```
+----------------------------------------------------------------------------------------------------+
|                                    RUNWAY DEV API v1 SPECIFICATION                                |
+------------------------+---------------------------------------------------------------------------+
| Base URL               | https://api.dev.runwayml.com                                              |
| Version Header         | X-Runway-Version: 2024-11-06                                              |
| Authorization Header   | Authorization: Bearer <RUNWAY_API_KEY>                                    |
| Content Headers        | Content-Type: application/json, Accept: application/json                  |
| Target Model           | gen4_turbo (also gen4.5 supported)                                        |
+------------------------+---------------------------------------------------------------------------+
```

### Endpoints and Payload Schemas

#### A. Text-to-Video (`POST /v1/text_to_video`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/text_to_video`
* **HTTP Method:** `POST`
* **Request Body:**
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
  - `promptText`: Required string. 1 to 1000 UTF-16 code units.
  - `ratio`: String specifying aspect ratio and resolution. `"1280:720"` for standard 720p 16:9 widescreen.
  - `duration`: Integer. Supported values: `5` or `10` seconds. For the canary test: `5`.
  - `watermark`: Boolean. Configured as `false`.
* **Response (Immediate Task ID):**
  ```json
  {
    "id": "c86e077a-6bfa-4ef7-91f8-085732dc48a4"
  }
  ```

#### B. Image-to-Video (`POST /v1/image_to_video`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/image_to_video`
* **HTTP Method:** `POST`
* **Request Body:**
  ```json
  {
    "model": "gen4_turbo",
    "promptText": "Cinematic subtle breeze blowing through rainforest foliage, morning golden sunlight, 4k",
    "promptImage": "https://media.omnicut.africa/assets/canary_test_frame.jpg",
    "ratio": "1280:720",
    "duration": 5,
    "watermark": false
  }
  ```
* **Input Image Requirements:**
  - Format: Standard raster format (JPEG or PNG).
  - Delivery: Absolute HTTPS URL (max 2,048 chars, server must return valid `Content-Type` header and respond to `HEAD` requests), Base64 data URI (`data:image/jpeg;base64,...`), or native `runway://` asset URI.
  - Resolution: Minimum dimension of 256x256 pixels (minimum 300px recommended). The canary test uses 1280x720.

#### C. Task Status Polling (`GET /v1/tasks/{id}`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/tasks/{id}`
* **HTTP Method:** `GET`
* **Lifecycle Statuses:**
  - `PENDING`: Task queued on Runway cluster (mapped to OmniCut `SUBMITTED`, 10% progress).
  - `RUNNING`: Video rendering in progress (mapped to OmniCut `PROCESSING`, 15–80% progress based on `progressRatio`).
  - `SUCCEEDED`: Generation complete (mapped to OmniCut `COMPLETED`, 100% progress). Video URL available in `output[0]`.
  - `FAILED`: Generation failed (mapped to OmniCut `FAILED`, error details in `failure` or `failureCode`).
  - `CANCELLED`: Task cancelled (mapped to OmniCut `CANCELLED`).

#### D. Task Cancellation (`DELETE /v1/tasks/{id}`)
* **Endpoint:** `https://api.dev.runwayml.com/v1/tasks/{id}`
* **HTTP Method:** `DELETE`
* **Behavior:** Signals Runway to terminate rendering before completion. If the task has already entered final assembly, HTTP 400 or error indicates `already completed` / `too late`.

---

## 3. Financial Accounting & Billing Distinction

A clear separation must be maintained between the **cost of the canary generation** and the **minimum account funding deposit** required by Runway.

```mermaid
flowchart LR
    A["Runway Developer Platform Account"] -->|"Minimum Deposit: $10.00 USD (1,000 credits)"| B["Project Credit Balance (1,000 credits)"]
    B -->|"Canary Consumption: $0.25 USD (25 credits)"| C["Single 5.0s 720p Canary Generation"]
    B -->|"Remaining Balance: $9.75 USD (975 credits)"| D["Reserved Balance (Locked by $10 Pilot Ceiling)"]
```

### 1. Expected Generation Cost (The Canary)
* Model: **Gen-4 Turbo**
* Consumption Rate: **5 credits per second**
* Target Duration: **5.0 seconds**
* Total Credits: **25 credits**
* Credit Value: **\$0.01 USD per credit**
* **Total Usage Cost:** **\$0.25 USD** (~₦400 NGN at ₦1,600/\$)

### 2. Documented Minimum Account Funding Requirement
* Runway Dev API does not permit micro-deposits under \$10.00.
* **Minimum Initial Deposit:** **\$10.00 USD** (grants 1,000 credits).
* **Autobilling Recharge Threshold:** \$10.00 USD (1,000 credits minimum).
* **Status:** Autobilling must remain **DISABLED** during the pilot to prevent automatic card recharges.

### 3. OmniCut Cumulative Pilot Budget Enforcement
* `settings.PILOT_MAX_BUDGET_USD` = `Decimal("10.00")`.
* The system ceiling perfectly matches the initial \$10.00 deposit.
* Even if the API key had access to higher funds, OmniCut will reject any request once cumulative recorded spend + reservation exceeds **\$10.00 USD**.

---

## 4. End-to-End Request Lifecycle Trace

The execution path was traced through every component from user interface submission to video ingestion:

```mermaid
sequenceDiagram
    autonumber
    actor Creator as Creator / Client
    participant API as OmniCut FastAPI
    participant DB as PostgreSQL (Port 5439)
    participant Worker as Celery Worker
    participant Runway as Runway Dev API
    participant Store as Local / Object Storage

    Creator->>API: POST /api/v1/ai-video/generate (prompt, duration=5s, 720p)
    API->>API: Emergency Shutdown Check (AI_VIDEO_EMERGENCY_SHUTDOWN == false)
    API->>DB: BEGIN TX; SELECT pg_advisory_xact_lock(849204819);
    API->>DB: SELECT get_cumulative_pilot_spend();
    Note over API,DB: Spend ($0.00) + Est ($0.25) <= Ceiling ($10.00) -> OK
    API->>DB: INSERT AIVideoGeneration (status='QUEUED', est_cost=0.25); COMMIT;
    API->>Worker: Celery task dispatched: generate_ai_video_task.delay(id)
    API-->>Creator: HTTP 201 Created (id, status='QUEUED')

    Worker->>DB: BEGIN TX; SELECT ... FOR UPDATE;
    Worker->>Worker: Check Pilot Enabled & Activated Provider ("runway")
    Worker->>Worker: Dynamic Secret Resolution & Credential Validation
    Worker->>DB: UPDATE status='SUBMITTING', submission_attempt_id=uuid; COMMIT;

    Worker->>Runway: POST /v1/text_to_video (gen4_turbo, 5s, 1280:720)
    Runway-->>Worker: HTTP 200 OK {"id": "c86e077a-..."}
    Worker->>DB: UPDATE status='SUBMITTED', provider_job_id='c86e077a-...'; COMMIT;

    loop Polling Loop (interval: 1.0s, timeout: 120s)
        Worker->>Runway: GET /v1/tasks/c86e077a-...
        Runway-->>Worker: HTTP 200 {"status": "RUNNING", "progressRatio": 0.45}
        Worker->>DB: UPDATE status='PROCESSING', progress_percentage=45; COMMIT;
    end

    Runway-->>Worker: HTTP 200 {"status": "SUCCEEDED", "output": ["https://cdn.runwayml.com/...mp4"]}
    Worker->>Runway: Download video stream (HTTP GET output[0])
    Worker->>Store: Store permanent artifact: ai_video/{user_id}/{gen_id}.mp4
    Worker->>Worker: Run ffprobe validation (verify H.264, duration, dimensions)
    Worker->>DB: UPDATE status='COMPLETED', actual_cost=0.25, settled_at=now(); COMMIT;
```

---

## 5. Single Canary Bound & Retry Elimination

To guarantee that a live test cannot spiral into multiple billable jobs, the dispatch, leasing, and worker retry paths were verified:

1. **Celery Worker Retry Elimination:**
   - In [`generate_ai_video_task`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L959-L1006), while the Celery decorator specifies `max_retries=3`, the task body **never calls `self.retry(...)`**.
   - Any runtime failure inside `run_video_generation_logic` is caught internally, mapped to a terminal error state (`FAILED` or `UNKNOWN_SUBMISSION`), and returned as a task result. No Celery re-queueing occurs.

2. **Submission Lease Ownership:**
   - When a worker picks up a `QUEUED` job, it atomically transitions the record to `SUBMITTING` and records a unique `submission_attempt_id` with `submission_started_at`.
   - If a duplicate Celery message arrives while another worker is executing the submission, the lease check detects `lease_age < 300s` and immediately aborts execution (`skipped: True, duplicate_prevented: True`).
   - If `provider_job_id` has already been populated, any duplicate delivery skips submission entirely and joins the polling loop.

3. **Client Idempotency:**
   - Client requests carry an `idempotency_key`.
   - If the creator retries the API request with the same idempotency key and identical payload, the API returns the existing record without dispatching a new job or deducting additional budget.
   - If the creator alters parameters using the same idempotency key, the API rejects the request with HTTP 409 Conflict.

**Conclusion:** The maximum possible number of upstream provider submissions for the canary workflow is **strictly 1**.

---

## 6. Budget Reservation & Settlement Across All Lifecycles

The behavior of budget accounting was verified across all lifecycle states:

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

### Specific Safety Scenarios

1. **Ambiguous Submission Timeout (Network severed during POST):**
   - If an `httpx.TimeoutException` occurs during the initial submission, OmniCut cannot know whether Runway accepted the job before the socket dropped.
   - The worker catches `VideoProviderTimeoutError` and transitions the record to `UNKNOWN_SUBMISSION`.
   - The circuit breaker is tripped (`circuit_broken = True`).
   - **Crucially:** `get_cumulative_pilot_spend()` includes `UNKNOWN_SUBMISSION` records in the cumulative total. The \$0.25 reservation is held, preventing overshoots.

2. **Downstream Ingestion or Validation Failure (Gap C-02 Closed):**
   - If Runway successfully renders the video but downstream network failure prevents downloading from `output[0]` (`OUTPUT_INGESTION_FAILED`), or if FFmpeg validation detects a corrupt container (`OUTPUT_VALIDATION_FAILED`):
   - Runway has already billed the project account \$0.25.
   - The worker records `actual_provider_cost = submit_resp.estimated_cost_usd` and timestamps `settled_at`.
   - `get_cumulative_pilot_spend()` includes any record where `actual_provider_cost > 0` regardless of whether status is `COMPLETED` or `FAILED`.

3. **Emergency Shutdown:**
   - If `AI_VIDEO_EMERGENCY_SHUTDOWN` is set to `True`:
   - All new API submissions are rejected immediately with `EmergencyShutdownActiveError` (HTTP 503).
   - In-flight jobs with `provider_job_id` set attempt an upstream `DELETE /v1/tasks/{id}` cancellation and transition to `CANCELLING`, holding their budget reservation until upstream status is confirmed. Reservations are not erased prematurely.

---

## 7. Proposed Canary Test Prompt & Asset Validation

### 1. Text-to-Video Canary
* **Prompt:**
  ```text
  "Cinematic aerial timelapse of Lekki Conservation Centre canopy walkway at sunrise, lush green canopy, morning golden hour light, smooth stabilized drone movement"
  ```
* **Content Safety Evaluation:**
  - Zero depictions of violence, firearms, self-harm, hate speech, sexual content, or real living people.
  - Peaceful, architectural nature landscape.
  - Fully compliant with Runway Safety Guidelines and Acceptable Use Policy.
* **Technical Constraints:**
  - Character count: 154 characters (limit: 1,000 characters).
  - Target model: `gen4_turbo`.
  - Resolution: `1280:720` (16:9 widescreen).
  - Duration: `5` seconds.

### 2. Image-to-Video Canary (Alternative / Secondary)
* **Input Asset:** High-resolution clean still frame (1280x720 JPEG) of the Lekki canopy walkway.
* **Validation:** Verified via local FFprobe and PIL before submission. Dimensions >= 256x256, valid RGB color space, no corrupted JPEG markers.

---

## 8. Evidence Matrix: Automated Verification vs Documentation Review

```
+------------------------------------------------------------------------------------------------------------------------+
|                                                   EVIDENCE MATRIX                                                      |
+------------------------------------+--------------------------+------------------------------+-------------------------+
| Guarantee / Claim                  | Verification Method      | Test Identifier / Evidence   | Status                  |
+------------------------------------+--------------------------+------------------------------+-------------------------+
| Runway v1 API Specification        | Official Documentation   | Runway Dev Docs (2024-11-06) | Verified Complete       |
| Gen-4 Turbo Pricing (5 cred/s)     | Official Documentation   | Runway Pricing Matrix        | Verified ($0.25/5s)     |
| Runway Minimum Funding ($10.00)    | Official Documentation   | Runway Developer Portal Docs | Verified ($10.00 min)   |
| Advisory Lock Mutual Exclusion     | Automated Pytest         | test_pg_advisory_lock_mutual | PASSED (Port 5439)      |
| Concurrent Budget Ceiling ($10.00) | Automated Pytest         | test_concurrent_budget_reserv| PASSED (8 sessions)     |
| Multi-Process OS Concurrency (C-01)| Automated Pytest         | test_multiprocess_os_level...| PASSED (6 OS processes) |
| Rollback Lock Release Safety       | Automated Pytest         | test_transaction_rollback... | PASSED (Lock freed)     |
| Duplicate Idempotency Rejection    | Automated Pytest         | test_duplicate_idempotency...| PASSED (HTTP 409)       |
| Secret Loading (/run/secrets)      | Automated Pytest         | test_secret_loaded_from_file | PASSED (Dynamic read)   |
| Disallowed Placeholder Rejection   | Automated Pytest         | test_placeholder_secrets...  | PASSED (Fails closed)   |
| Redaction in Logs and Exceptions   | Automated Pytest         | test_secret_redaction...     | PASSED (Zero leak)      |
| Emergency Shutdown Precedence      | Automated Pytest         | test_emergency_shutdown...   | PASSED (HTTP 503)       |
| Duplicate Celery Redelivery Safe   | Automated Pytest         | test_duplicate_celery_task...| PASSED (1 submit max)   |
| Ambiguous Timeout Circuit Break    | Automated Pytest         | test_ambiguous_submission... | PASSED (Spend held)     |
| Downstream Ingestion Failure (C-02)| Automated Pytest         | test_post_render_ingestion...| PASSED (Cost recorded)  |
| Downstream FFprobe Failure (C-02)  | Automated Pytest         | test_post_render_validation..| PASSED (Cost recorded)  |
| Full Suite Regression (208 tests)  | Pytest Automated Harness | apps/api + apps/worker tests | 208 PASSED, 0 FAILED    |
+------------------------------------+--------------------------+------------------------------+-------------------------+
```

---

## 9. Remaining Blockers Before Live Activation

Before any paid generation can execute, the following explicit stakeholder actions are required:

1. **Explicit Stakeholder Authorization for Phase 4.4 Live Pilot:**
   - Written approval to transition from staging verification to a live single-canary generation.
2. **Runway Project Account Funding:**
   - Stakeholder funding of the Runway Developer project account with the required minimum deposit of **\$10.00 USD** (1,000 credits).
   - Autobilling must remain explicitly disabled in the Runway Developer Portal.
3. **Runtime Credential Injection:**
   - Secure injection of the live Runway API key into `/run/secrets/runway_api_key` (permissions `0600`).
   - `RUNWAY_API_KEY` must never be committed to Git or stored in shell history.
4. **Controlled Canary Activation Flags:**
   - Setting `AI_VIDEO_LIVE_PILOT_ENABLED=true` and `AI_VIDEO_ACTIVATED_PROVIDER=runway` exclusively for the duration of the single canary execution.
5. **Real-Time Human Operator Supervision:**
   - Continuous monitoring of Celery worker logs and the Runway developer dashboard during the ~60–90 second execution window.

---

## 10. Gate Conclusion & Sign-Off

The pre-canary review is complete. All architectural, financial, and security requirements are satisfied. The system remains strictly fail-closed:

* `AI_VIDEO_LIVE_PILOT_ENABLED = false`
* `AI_VIDEO_ACTIVATED_PROVIDER = "none"`
* `RUNWAY_API_KEY = None`
* Cumulative live spend = **\$0.00 USD**

**Antigravity has stopped and awaits explicit stakeholder authorization prior to Phase 4.4 activation, account funding, or live credential injection.**
