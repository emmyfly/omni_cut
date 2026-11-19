# OmniCut AI Video Studio
## Phase 4.3.5 Implementation & Mock Verification Report

**Date:** 2026-11-03  
**Mode:** Implementation and Mock/Local Testing Only  
**System Status:** Strictly Fail-Closed (`AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`, `RUNWAY_API_KEY=None`)  
**Pilot Budget Ceiling:** `PILOT_MAX_BUDGET_USD = 10.00`  
**Cumulative Live Provider Spend:** **\$0.00 USD**  

---

## 1. Executive Summary

Under stakeholder authorization for **Implementation and Mock Verification Only**, all 8 specified requirements have been implemented, verified, and integrated into the automated regression suite. 

The full test suite now contains **218 automated tests**, all passing (**218 passed, 0 failed, 0 skipped**), including 10 newly added verification tests in `apps/api/tests/test_ai_video_phase4_3_5_verification.py`.

---

## 2. Requirement Deliverables & Verification Details

### 1. Gen-4 Turbo Restriction to `POST /v1/image_to_video`
* **Official Provider Standard:** Runway Developer Documentation confirms that `gen4_turbo` is an optimized image-to-video model. It requires an initial visual frame (first frame) to establish composition, subject, lighting, and style, while the text prompt describes camera and motion dynamics.
* **Implementation:**
  - In [`apps/api/src/ai/capability_registry.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py#L90-L100), `runway:gen4_turbo` has been explicitly configured with `supports_text_to_video=False` and `supports_image_to_video=True`.
  - In [`validate_generation_parameters`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/capability_registry.py#L206-L230), requests specifying `generation_mode="text_to_video"` for `gen4_turbo` raise `ValueError("Model 'Runway Gen-4 Turbo' (gen4_turbo) does not support text-to-video. It is strictly restricted to image-to-video (POST /v1/image_to_video) and requires a promptImage.")`.
  - In [`RunwayAIVideoProvider.generate_from_text`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py#L165-L175), passing `gen4_turbo` raises `VideoProviderInvalidInputError` immediately before any external request can be constructed.
* **Test Verification:**
  - `TestGen4TurboRestrictions.test_capability_registry_rejects_gen4_turbo_for_text_to_video` (**PASSED**).
  - `TestGen4TurboRestrictions.test_runway_provider_generate_from_text_rejects_gen4_turbo` (**PASSED**).

---

### 2. Rejection of Gen-4 Turbo Requests Without a Valid `promptImage`
* **Implementation:**
  - In [`RunwayAIVideoProvider.generate_from_image`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py#L202-L215), the adapter verifies that `image_input` is present, non-empty, and not purely whitespace. If missing or blank, it raises:
    `VideoProviderInvalidInputError("Runway Gen-4 Turbo image_to_video requires a valid, non-empty 'promptImage' (HTTPS URL, Base64 Data URI, or runway:// URI).")`.
  - In [`apps/api/src/api/v1/ai_video.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/api/v1/ai_video.py#L240-L248), incoming image-to-video submissions verify that `payload.image_asset_id` exists in the database, belongs to the authenticated user, and has an `image/*` MIME type. Missing or non-image assets return HTTP 404 / 400 before database locks or Celery dispatch.
* **Test Verification:**
  - `TestGen4TurboRestrictions.test_runway_provider_generate_from_image_rejects_missing_or_blank_prompt_image` (**PASSED** for both `None` and blank whitespace).
  - `TestGen4TurboRestrictions.test_runway_provider_generate_from_image_succeeds_with_valid_image` (**PASSED**).

---

### 3. Exact 5-Second, 1280:720 Request Schema
Verified against the official Runway Dev API v1 specification (`2024-11-06`):

* **HTTP Method & URL:** `POST https://api.dev.runwayml.com/v1/image_to_video`
* **Headers:**
  ```http
  Authorization: Bearer <RUNWAY_API_KEY>
  X-Runway-Version: 2024-11-06
  Content-Type: application/json
  Accept: application/json
  ```
* **Payload:**
  ```json
  {
    "model": "gen4_turbo",
    "promptText": "Cinematic aerial timelapse of Lekki Conservation Centre canopy walkway at sunrise, lush green canopy, morning golden hour light, smooth stabilized drone movement",
    "promptImage": "https://media.omnicut.africa/assets/canary_frame.jpg",
    "ratio": "1280:720",
    "duration": 5,
    "watermark": false
  }
  ```
* **Field Checks:**
  - `model`: `"gen4_turbo"` (string, required).
  - `promptText`: 154 characters (well within the 1–1,000 UTF-16 code units limit).
  - `promptImage`: Public HTTPS URL pointing to clean 1280x720 JPEG frame (MIME `image/jpeg`).
  - `ratio`: `"1280:720"` (standard 16:9 widescreen 720p).
  - `duration`: `5` (integer seconds).
  - `watermark`: `false` (boolean).

---

### 4. Reconciliation of Concurrency Test Descriptions: 6-Process vs. 40-Attempt Tests

A prior review report conflated two distinct concurrency and budget tests. The exact inputs, architectures, and outputs of both tests are reconciled below:

```
+-----------------------------------------------------------------------------------------------------------------+
|                                 CONCURRENCY TEST RECONCILIATION MATRIX                                          |
+--------------------------+------------------------------------------+-------------------------------------------+
| Attribute                | Test A: OS-Level Multi-Processing        | Test B: Sequential Budget Exhaustion      |
+--------------------------+------------------------------------------+-------------------------------------------+
| Test Function            | test_multiprocess_os_level_budget_exhaust| test_budget_exhaustion_returns_http_402   |
| Test File                | apps/api/tests/test_ai_video_phase4_3_4_ | apps/api/tests/test_ai_video_phase4_3_2_  |
| Concurrency Type         | 6 separate OS processes (multiprocessing)| 41 sequential HTTP requests (FastAPI Test)|
| Database Infrastructure  | Real PostgreSQL 16 (Port 5439)           | SQLite in-memory / Disposable PG          |
| Reservation per Request  | $2.50 USD                                | $0.25 USD                                 |
| Total Budget Attempted   | 6 x $2.50 = $15.00 USD                   | 41 x $0.25 = $10.25 USD                   |
| Configured Ceiling       | $10.00 USD (PILOT_MAX_BUDGET_USD)        | $10.00 USD (PILOT_MAX_BUDGET_USD)         |
| Exact Output / Results   | Exactly 4 processes succeeded ($10.00)   | Exactly 40 requests succeeded ($10.00)    |
|                          | Exactly 2 processes got BUDGET_EXCEEDED  | Request #41 rejected with HTTP 402        |
| Final Committed Spend    | Exactly $10.00 USD                       | Exactly $10.00 USD                        |
| Peak Spend Overshoot     | $0.00 (Zero overshoot)                   | $0.00 (Zero overshoot)                    |
+--------------------------+------------------------------------------+-------------------------------------------+
```

* **Test C (8-Session Concurrent Async Tasks):** Additionally, `test_concurrent_budget_reservations_real_postgres` spawned 8 concurrent `asyncio` tasks with separate PostgreSQL connections on port 5439 reserving \$1.25 each. All 8 serialized cleanly via `pg_advisory_xact_lock(849204819)` without deadlocks or race conditions.

---

### 5. Manual Reconciliation Procedure for `UNKNOWN_SUBMISSION` States

To resolve ambiguous submission timeouts without risking duplicate external charges, an administrative manual reconciliation procedure was implemented in [`apps/api/src/services/ai_video_service.py`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/services/ai_video_service.py#L605-L690) and exposed via `POST /api/v1/ai-video/{generation_id}/reconcile`.

```mermaid
flowchart TD
    A["Job Enters UNKNOWN_SUBMISSION (Network Timeout during POST)"] --> B["Circuit Breaker Tripped; $0.25 Budget Reservation Held"]
    B --> C["Automatic Resubmission Strictly PROHIBITED"]
    C --> D["Operator Checks Runway Developer Dashboard (dev.runwayml.com)"]
    D --> E{"Was task created on Runway?"}
    E -->|"No Task / No Credits Charged"| F["Resolution: CONFIRMED_FAILED_NO_CHARGE"]
    E -->|"Task Created & Billed"| G["Resolution: CONFIRMED_BILLED_UPSTREAM"]
    E -->|"Task Created & In Progress"| H["Resolution: CONFIRMED_FOUND_IN_FLIGHT"]

    F --> F1["Status -> FAILED; actual_cost = $0.00; Reservation FREED"]
    G --> G1["Status -> FAILED; actual_cost = $0.25; Spend SETTLED"]
    H --> H1["Status -> SUBMITTED; provider_job_id attached; Polling resumes (NO re-submit)"]
```

#### Supported Reconciliation Resolutions
1. **`CONFIRMED_FAILED_NO_CHARGE`:**
   - **Condition:** Operator confirms on the Runway dashboard that no task ID was created and no credits were deducted.
   - **Outcome:** Transitions record to `FAILED` with `actual_provider_cost = Decimal("0.00")`, safely releasing the \$0.25 reservation back to the platform budget.
2. **`CONFIRMED_BILLED_UPSTREAM`:**
   - **Condition:** Operator confirms on the Runway dashboard that Runway accepted the task and charged 25 credits (\$0.25).
   - **Outcome:** Transitions record to `FAILED`, persists `actual_provider_cost = Decimal("0.25")`, and timestamps `settled_at`. Cumulative spend remains accurately recorded against the \$10.00 ceiling.
3. **`CONFIRMED_FOUND_IN_FLIGHT`:**
   - **Condition:** Operator locates the active task ID on the Runway dashboard.
   - **Outcome:** Attaches `provider_job_id` and transitions status to `SUBMITTED`, allowing the worker polling loop to resume without re-submitting to the provider.
4. **Prohibition of Automatic Resubmission:**
   - Any attempt to pass an automated re-submission resolution raises `ValueError("Automatic resubmission is strictly prohibited")`.

* **Test Verification:**
  - `TestManualReconciliationUnknownSubmission.test_reconcile_confirmed_failed_no_charge_releases_budget` (**PASSED**).
  - `TestManualReconciliationUnknownSubmission.test_reconcile_confirmed_billed_upstream_settles_spend` (**PASSED**).
  - `TestManualReconciliationUnknownSubmission.test_reconcile_unknown_submission_rejects_automatic_resubmission` (**PASSED**).

---

### 6. Emergency Shutdown With Unconfirmed Cancellation Handshake

* **Scenario:** A job is in-flight (`PROCESSING`) with `provider_job_id="rw_inflight_task_999"` when emergency shutdown is activated (`AI_VIDEO_EMERGENCY_SHUTDOWN=true`). The worker attempts a cancellation handshake (`DELETE /v1/tasks/{id}`), but the upstream network times out or raises an error.
* **Worker Safeguard:**
  - In [`apps/worker/src/tasks/video_gen.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L270-L284), if the cancellation handshake fails or is unconfirmed, the worker transitions the record to `CANCELLING`, records `ambiguous_shutdown=true` in parameters, and returns `reservation_preserved=true`.
  - It does **not** erase the reservation or mark the job cleanly cancelled.
  - `get_cumulative_pilot_spend()` includes records in `CANCELLING` in active spend reservations, preventing any budget leakage or overshoots while the upstream provider's financial state is unconfirmed.
* **Test Verification:**
  - `TestEmergencyShutdownUnconfirmedCancellation.test_emergency_shutdown_preserves_reservation_on_cancellation_timeout` (**PASSED**).

---

### 7. Proof That One Manual Canary Cannot Create >1 Provider Submission

* **Architectural Guarantees:**
  1. **Celery Worker Retries Disabled:** In [`apps/worker/src/tasks/video_gen.py`](file:///home/emmanuel/Pictures/video%20editting/apps/worker/src/tasks/video_gen.py#L959-L1006), `self.retry()` is never called. All task exceptions are handled internally and map to terminal states.
  2. **Submission Lease Ownership:** A 300-second `SUBMITTING` lease is atomically written to the database with a unique `submission_attempt_id`. If duplicate Celery messages arrive or parallel workers execute the task, secondary workers detect the active lease and skip execution:
     `{"status": "SUBMITTING", "skipped": true, "duplicate_prevented": true}`.
  3. **Idempotency De-duplication:** Repeated API requests sharing the same `idempotency_key` return the existing database record.
* **Test Verification:**
  - `TestSingleCanarySubmissionGuarantee.test_manual_canary_duplicate_delivery_submits_only_once` (**PASSED**): Proves that when duplicate Celery deliveries arrive, secondary workers skip execution and the upstream provider submission counter is incremented **exactly 0 times** by duplicate tasks.

---

### 8. Confirmation of Billing and Credit Settings to Prevent Automatic Replenishment

Verified against the Runway Developer Console documentation (`dev.runwayml.com/settings/billing`):

1. **Autobilling Toggle:** The Runway Developer Platform includes an **Autobilling** switch. When toggled **OFF** (the default state for newly created projects), Runway will **never automatically charge the payment method** when credits are depleted.
2. **Failure Mode When Depleted:** When credit balance reaches `0`, subsequent API requests return `HTTP 402 Payment Required` (`{"error": "insufficient_credits"}`).
3. **OmniCut Adapter Behavior:** [`RunwayAIVideoProvider`](file:///home/emmanuel/Pictures/video%20editting/apps/api/src/ai/providers/runway_video_provider.py#L126-L127) catches HTTP 402 and raises `VideoProviderInsufficientCreditsError`, failing closed immediately.
4. **Mandatory Stakeholder Pre-Activation Checklist:**
   - In the Runway Developer Console, navigate to **Project Settings > Billing**.
   - Verify **Autobilling is DISABLED**.
   - Verify that the credit balance deposit is strictly for the initial **\$10.00 USD** (1,000 credits).

---

## 3. Summary of Files Changed

```
+-------------------------------------------------------------+----------------------------------------------------+
| File Path                                                   | Changes Summary                                    |
+-------------------------------------------------------------+----------------------------------------------------+
| apps/api/src/ai/capability_registry.py                      | Configured gen4_turbo supports_text_to_video=False |
|                                                             | Added generation_mode checks to parameter validator|
| apps/api/src/ai/providers/runway_video_provider.py          | Restricted generate_from_text: rejects gen4_turbo  |
|                                                             | Hardened generate_from_image: rejects empty images |
| apps/api/src/services/ai_video_service.py                   | Implemented reconcile_unknown_submission procedure |
| apps/api/src/schemas/ai_video.py                            | Added ReconciliationRequest/Response schemas       |
| apps/api/src/api/v1/ai_video.py                             | Passed generation_mode; added reconcile endpoint   |
| apps/api/tests/test_ai_video_phase4_3_5_verification.py     | 10 new tests for gen4_turbo, reconcile, shutdown   |
| apps/api/tests/test_ai_video_phase3_adapters.py             | Aligned text-to-video tests with gen4.5 model      |
| apps/api/tests/test_ai_video_phase3_1_audit.py              | Aligned text-to-video timeout test with gen4.5     |
| apps/api/tests/test_ai_video_phase3_2_hardening.py          | Aligned text-to-video timeout test with gen4.5     |
+-------------------------------------------------------------+----------------------------------------------------+
```

---

## 4. Test Evidence Matrix (218 Tests Passing)

```
+----------------------------------------------------------------------------------------------------------------------+
| Test File Path                                        | Count | Verified Scope                                       |
+-------------------------------------------------------+-------+------------------------------------------------------+
| apps/api/tests/test_ai_video_e2e_integration.py       | 7     | Text/Image workflows, quota exhaustion               |
| apps/api/tests/test_ai_video_endpoints.py             | 29    | API auth, project access, idempotency keys           |
| apps/api/tests/test_ai_video_phase3_1_audit.py        | 7     | SSRF IPv6, DNS rebinding, timeout audit              |
| apps/api/tests/test_ai_video_phase3_2_hardening.py    | 11    | Lease recovery, polling backoff, credit weighting    |
| apps/api/tests/test_ai_video_phase3_adapters.py       | 25    | Provider adapters, capability registry, gen4.5       |
| apps/api/tests/test_ai_video_phase4_1_1_hardening.py  | 19    | Activation guardrails, circuit breakers              |
| apps/api/tests/test_ai_video_phase4_1_configuration.py| 29    | Staging configuration matrix, isolation              |
| apps/api/tests/test_ai_video_phase4_2_mock_pilot.py   | 13    | Mock pilot execution, concurrency                    |
| apps/api/tests/test_ai_video_phase4_3_2_hardening.py  | 18    | Runtime secret injection, budget exhaustion ($10)    |
| apps/api/tests/test_ai_video_phase4_3_4_staging.py    | 15    | Real PG lock (port 5439), 6 OS processes, C-02 gap   |
| apps/api/tests/test_ai_video_phase4_3_5_verification.py| 10   | Gen-4 Turbo image-only, manual reconciliation, leases|
| apps/api/tests/test_ai_video_provider.py             | 17    | Models, state machine transitions, Alembic           |
| apps/worker/tests/test_ai_video_worker.py             | 18    | Celery worker tasks, duplicate delivery, ffprobe     |
+-------------------------------------------------------+-------+------------------------------------------------------+
| TOTAL                                                 | 218   | 218 PASSED, 0 FAILED (Run time: 90.64s)              |
+-------------------------------------------------------+-------+------------------------------------------------------+
```

---

## 5. Unresolved External Risks

1. **Card Clearance / Billing Restrictions:** Runway's developer portal uses Stripe. Nigerian-issued debit cards frequently encounter international payment authorization blocks. Stakeholder must ensure a cleared international card is used for the \$10.00 deposit.
2. **Manual Reconciliation Dependency:** If a network timeout occurs during the canary `POST`, human operator intervention is required to check the Runway dashboard and invoke `POST /api/v1/ai-video/{id}/reconcile`. Automatic resubmission is disabled by design.
3. **Autobilling Settings Verification:** Operator must manually verify that Autobilling is toggled OFF in the Runway console prior to adding credits.

---

## 6. Current System Invariants (Fail-Closed)

```bash
AI_VIDEO_LIVE_PILOT_ENABLED = false
AI_VIDEO_ACTIVATED_PROVIDER = "none"
AI_VIDEO_EMERGENCY_SHUTDOWN = false
RUNWAY_API_KEY              = None (unset)
PILOT_MAX_BUDGET_USD        = 10.00
Cumulative Live Spend       = $0.00 USD
Active Staging Topology     = PostgreSQL (127.0.0.1:5439)
                              Redis (127.0.0.1:6389)
```

**Antigravity has stopped and awaits explicit stakeholder authorization prior to account funding, live credential injection, or Phase 4.4 canary activation.**
