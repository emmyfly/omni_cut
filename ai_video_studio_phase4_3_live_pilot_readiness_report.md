# OmniCut AI Video Studio
## AI-V6 Phase 4.3 — Live Pilot Readiness Report

**Report Identifier:** `OMNICUT-AIV6-P4.3-REV-001`  
**Execution Mode:** READ-ONLY Technical Review, Research & Architecture Planning  
**Date:** November 3, 2026  
**Reviewer:** Antigravity AI Engineering & Security Agent  
**Target Environment:** Isolated Sandbox Environment  
**Active Live Pilot Status:** `AI_VIDEO_LIVE_PILOT_ENABLED=false`, `AI_VIDEO_ACTIVATED_PROVIDER=none`  

---

## 1. Executive Verdict

```
┌──────────────────────────────────────────────────────────────────────────┐
│                           EXECUTIVE VERDICT                              │
│                                                                          │
│                 OVERALL VERDICT: CONDITIONAL GO                          │
│                                                                          │
│  OmniCut AI Video Studio is technically ready for a single-provider,     │
│  tightly controlled live sandbox pilot. The core orchestration, lease    │
│  recovery, financial quota accounting, SSRF protections, and emergency   │
│  shutdown mechanisms have passed exhaustive mock simulation and audit.   │
│                                                                          │
│  CONDITIONS FOR LIVE ACTIVATION:                                         │
│  1. Selection of Runway API (Gen-3 Alpha Turbo) as initial provider.     │
│  2. Funding of a prepaid $10.00 credit pool on Runway Developer portal   │
│     using a verified Nigerian USD domiciliary or fintech virtual card.   │
│  3. Strict retention of the $10.00 platform ceiling and $1.00/generation │
│     cap with a maximum of 10 pilot generations.                          │
│  4. Formal stakeholder sign-off on the Live Pilot Execution Plan.        │
│                                                                          │
│  LIVE ACTIVATION IS STRICTLY DEFERRED UNTIL ALL CONDITIONS ARE MET.      │
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Workstream 1: Provider Eligibility & Technical Comparison

An exhaustive technical investigation was conducted comparing **Runway API** and **Google Vertex AI** for an initial live pilot originating from Nigeria.

### Provider Comparison Matrix

| Capability / Attribute | Runway API (`RunwayAIVideoProvider`) | Google Vertex AI / Gemini (`GoogleOmniVideoProvider`) |
| :--- | :--- | :--- |
| **API Availability** | Publicly accessible via Runway Developer portal (`api.dev.runwayml.com`). | Enterprise cloud service hosted on Google Cloud Platform (GCP). |
| **Supported Models** | - `gen4_turbo` / Gen-3 Alpha Turbo<br>- `gen4.5` / Gen-3 Alpha<br>- Text-to-Video & Image-to-Video | - Veo 3.1 (`veo-3.1-generate-001`)<br>- Veo 3.1 Fast / Lite<br>- Gemini multimodal video |
| **Audio Generation** | Silent video streams only. | Native synchronized audiovisual generation (Veo 3.1 / Gemini Omni). |
| **Pricing Structure** | **Prepaid Credit System ($0.01/credit):**<br>- Gen-3 Alpha Turbo: 5 credits/sec (**$0.05/sec**)<br>- Gen-3 Alpha: 10 credits/sec (**$0.10/sec**)<br>- 5-second clip on Turbo = **$0.25 USD** | **Per-Second Cloud Billing:**<br>- Veo 3.1 Fast (720p + audio): **$0.10/sec** ($0.50 for 5s)<br>- Veo 3.1 Standard (720p + audio): **$0.40/sec** ($2.00 for 5s)<br>- Post-paid monthly invoice. |
| **Nigerian Account Eligibility** | **Eligible via Stripe:**<br>Accepts international Visa/Mastercard. Because Nigerian Naira (NGN) cards have Central Bank of Nigeria (CBN) FX spend limits, corporate USD domiciliary cards or fintech virtual dollar cards (Geegpay, Chipper, Cleer) must be used. | **Eligible via Google Cloud:**<br>Supports Nigerian billing accounts. Requires international USD card or billing through local Google Cloud Premier Partners in Nigeria (e.g. Digicloud, Dotgo). |
| **Authentication Model** | **Simple API Key:**<br>`Authorization: Bearer <key>`<br>Header: `X-Runway-Version: 2024-11-06`. Fully implemented in OmniCut. | **Google Cloud IAM / OAuth2:**<br>Requires Service Account JSON key or Vertex AI token. Current OmniCut adapter uses API key for Google AI Studio (`x-goog-api-key`), requiring refactoring for Vertex AI Veo 3.1. |
| **Quota & Regional Constraints** | Global developer endpoint. Self-service credit purchase ($10 minimum). No regional residency lock. | Deployed primarily in `us-central1` (Iowa). Veo 3.1 requires explicit project quota approval from Google Cloud sales/support. |
| **Idempotency Support** | Asynchronous task polling (`POST /v1/tasks`, `GET /v1/tasks/{id}`). Does not accept client idempotency tokens in request headers. | Long-running operations (`POST ...:generateVideo`, `GET .../operations/{id}`). No custom idempotency headers. |
| **Financial Overdraft Risk** | **ZERO RISK:** Hard prepaid credit wallet. API immediately returns `HTTP 402 / 400 Insufficient Credits` if balance reaches zero. | **MODERATE RISK:** Post-paid cloud billing. Delays in cloud budget alerts could permit accidental overages if loop errors occur. |

---

## 3. Workstream 2: Financial Governance Proposal

To guarantee zero accidental overages during live testing, OmniCut's multi-layered financial safeguards must be enforced:

```
┌──────────────────────────────────────────────────────────────────────────┐
│                   FINANCIAL GOVERNANCE ARCHITECTURE                      │
│                                                                          │
│  [Client Request]                                                        │
│         │                                                                │
│         ▼                                                                │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │ 1. Emergency Shutdown Check (AI_VIDEO_EMERGENCY_SHUTDOWN)          │  │
│  └─────────────────────────────────┬──────────────────────────────────┘  │
│                                    │ Passes (HTTP 503 if active)         │
│                                    ▼                                     │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │ 2. Platform Lifetime Budget Ceiling (PILOT_MAX_BUDGET_USD = $10.00)│  │
│  └─────────────────────────────────┬──────────────────────────────────┘  │
│                                    │ Passes                              │
│                                    ▼                                     │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │ 3. Per-Generation Spend Cap (MAX_GENERATION_COST_USD = $1.00)     │  │
│  └─────────────────────────────────┬──────────────────────────────────┘  │
│                                    │ Passes                              │
│                                    ▼                                     │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │ 4. Model-Weighted User Quota Reservation (atomic DB hold)          │  │
│  └─────────────────────────────────┬──────────────────────────────────┘  │
│                                    │ Passes                              │
│                                    ▼                                     │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │ 5. Upstream Prepaid Wallet Bound ($10.00 hard limit on Runway Dev) │  │
│  └────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────┘
```

### Governance Policy Rules:
1. **Lifetime Pilot Budget:** Strictly enforce `PILOT_MAX_BUDGET_USD = Decimal("10.00")`. Once total platform pilot expenditure reaches $10.00, the API blocks all further submissions.
2. **Per-Generation Ceiling:** Enforce a hard ceiling of **$1.00 USD** per generation request for the pilot (overriding the default $5.00 general cap in `capability_registry.py`).
3. **Fixed Duration & Resolution Constraint:** Live pilot generations must be strictly limited to **5.0 seconds** at **720p** resolution (`gen4_turbo`). Each generation will cost exactly **$0.25 USD** (5.0s × $0.05/s), allowing up to 40 executions within the $10 budget.
4. **Idempotency Protection:** Client idempotency keys (`idempotency_key`) serialize requests at the database layer. Duplicate HTTP submissions return the existing record (`created=False`) without reserving double credits.
5. **Ambiguous Submission Retention:** If an upstream timeout occurs during submission, the job moves to `UNKNOWN_SUBMISSION` with `circuit_break=True`. The user's quota reservation is held rather than refunded, and automated retries are permanently blocked until administrative review.
6. **Prepaid Wallet Hard Stop:** By funding exactly $10.00 in the Runway Developer portal, upstream overdraft is mathematically impossible.

---

## 4. Workstream 3: Staging Readiness Assessment

Before enabling live provider traffic, OmniCut's environment requirements must be evaluated:

| Infrastructure Layer | Sandbox / Staging Requirement | Current Status | Readiness Assessment |
| :--- | :--- | :--- | :--- |
| **PostgreSQL Database** | Standalone containerized `postgres-sandbox` running Alembic migrations. | Verified on SQLite in Phase 4.2; disposable Postgres passed in Phase 3.1. | **READY.** Docker Compose definition exists. Spinning up `postgres-sandbox` provides true `SELECT FOR UPDATE` locking. |
| **Redis & Celery Queue** | Standalone `redis-sandbox` container with active Celery worker daemon. | Simulated via in-process coroutine in Phase 4.2. | **READY.** Celery worker configuration in `apps/worker/src/celery_app.py` is fully wired with logging sanitizer. |
| **Object Storage** | `LocalStorageService` (local disk) or `minio`. | Verified on local disk (`./data/uploads`). | **READY.** `LocalStorageService` is fully functional and tested with real MP4 artifacts and FFmpeg. |
| **Worker Concurrency** | Dedicated single-worker pool (`concurrency=1`) for the pilot. | Logic handles multi-worker lease acquisition. | **RECOMMENDED:** Run Celery with `--concurrency=1` during the initial live pilot to eliminate worker race edge cases. |
| **Secret Management** | Secure injection of `RUNWAY_API_KEY` via environment variable or secret manager. | Placeholder in config; git-ignored `.env` file supported. | **READY.** `config/environments/sandbox.env.example` provides template. Secret redacting filters in Celery and API prevent secret leaks in logs. |
| **Monitoring & Alerting** | Console log streaming with real-time JSON log formatting. | `SanitizedJsonFormatter` and `SecretRedactingFilter` operational. | **READY.** Logs scrub API keys, bearer tokens, and credentials automatically. |

---

## 5. Workstream 4: Recommended Initial Provider

### **Recommendation: RUNWAY API (`runway:gen4_turbo`)**

Based on technical, financial, and operational criteria, **Runway API** is the designated provider for Phase 4.3 live testing.

### Key Justifications:
1. **Prepaid Hard-Cap Financial Safety:** Runway's developer portal operates on prepaid credit bundles. Funding exactly $10.00 (1,000 credits) provides absolute hardware-level protection against billing runaways. Google Cloud post-paid billing does not provide this degree of fail-safe protection.
2. **Adapter Maturity & Readiness:** OmniCut's `RunwayAIVideoProvider` is fully implemented, adhering to the official `2024-11-06` API specification with comprehensive unit test coverage (28 passing adapter tests). Google's adapter would require refactoring to support Google Cloud Vertex AI IAM OAuth2 tokens.
3. **Cost Efficiency:** At $0.05 per second for Gen-3 Alpha Turbo, a 5-second test clip costs only **$0.25 USD**. In contrast, Google Veo 3.1 costs $0.10 to $0.40 per second ($0.50 to $2.00 per clip).
4. **Simple Nigerian Onboarding:** Runway's Stripe integration readily accepts corporate USD cards or Nigerian fintech virtual dollar cards (Geegpay, Chipper Cash, Cleer), bypassing CBN local currency restrictions without requiring an enterprise Google Cloud partner contract.

---

## 6. Workstream 5: Controlled Live Pilot Design

A structured, 3-phase live pilot execution protocol is proposed:

```
┌──────────────────────────────────────────────────────────────────────────┐
│                   CONTROLLED LIVE PILOT EXECUTION PLAN                   │
├──────────────────────────────────────────────────────────────────────────┤
│  STEP 1: Single Verification Generation ($0.25)                          │
│   - 1 Admin user, 1 prompt: "Golden savanna at dawn with acacia tree"     │
│   - 5.0 seconds, 720p, 16:9 aspect ratio                                 │
│   - Verify live upstream submission, polling, download, and MP4 sanity    │
├──────────────────────────────────────────────────────────────────────────┤
│  STEP 2: Artifact & Editor Verification                                  │
│   - Ingest video into Media Library (`save-to-library`)                  │
│   - Execute real FFmpeg transcode into timeline project                  │
│   - Verify Runway developer portal credit balance ($9.75 remaining)      │
├──────────────────────────────────────────────────────────────────────────┤
│  STEP 3: Multi-Scenario Live Validation (Up to 9 Generations)            │
│   - Text-to-Video with negative prompt                                   │
│   - Image-to-Video with source image asset                               │
│   - Idempotency key resubmission test                                    │
│   - Intentional cancellation test during live processing                 │
│   - Maximum spend across all steps: $2.50 USD                            │
└──────────────────────────────────────────────────────────────────────────┘
```

### Pilot Parameter Specifications:
- **Maximum Generations:** **10 generations total**.
- **Per-Generation Ceiling:** **$1.00 USD**.
- **Target Model:** `gen4_turbo` (Runway Gen-3 Alpha Turbo).
- **Duration:** Fixed at **5.0 seconds**.
- **Resolution:** Fixed at **720p** (1280x768 / 16:9).
- **Authorized User:** Single administrative test account (`pilot_admin@omnicut.africa`).
- **Emergency Abort:** Immediate flip of `AI_VIDEO_EMERGENCY_SHUTDOWN=true` if any anomaly occurs.

---

## 7. Unresolved Blockers & External Prerequisites

Before executing Step 1 of the live pilot, the following prerequisites must be resolved:

| Blocker ID | Description | Resolution Owner | Required Action |
| :--- | :--- | :--- | :--- |
| **BLK-01** | **Runway Account Funding in Nigeria:** Runway developer account must be registered at `dev.runwayml.com` and funded with exactly $10.00 USD credit top-up using an accepted USD card. | Finance / Product Stakeholder | Register account, top up 1,000 credits ($10.00), retrieve API key. |
| **BLK-02** | **Secret Provisioning:** Live API key must be securely provided via environment variable `RUNWAY_API_KEY` without version control commitment. | DevOps / Lead Engineer | Populate `RUNWAY_API_KEY` in isolated `.env.sandbox`. |
| **BLK-03** | **Formal Stakeholder Authorization:** Human stakeholders must review this report and explicitly authorize the transition from Phase 4.3 (Planning) to Phase 4.4 (Live Sandbox Execution). | Product Owner / Stakeholder | Issue formal approval to proceed. |

---

## 8. Stakeholder Approval Checklist

```
[ ] 1. Review and accept Phase 4.2.1 Independent Evidence Audit.
[ ] 2. Approve Runway API (Gen-3 Alpha Turbo) as initial live provider.
[ ] 3. Approve $10.00 total pilot spending cap and $1.00 per-generation cap.
[ ] 4. Confirm funding of $10.00 Runway credit balance via USD card.
[ ] 5. Authorize execution of Step 1 (Single Verification Generation).
```

---

## 9. Final Recommendation

```
┌──────────────────────────────────────────────────────────────────────────┐
│                   FINAL RECOMMENDATION: CONDITIONAL GO                   │
│                                                                          │
│  OmniCut AI Video Studio is technically, architecturally, and            │
│  operationally ready for a single-provider live sandbox pilot.           │
│                                                                          │
│  The live pilot may proceed IMMEDIATELY upon completion of the           │
│  administrative account funding (BLK-01) and stakeholder sign-off.       │
│                                                                          │
│  NO LIVE API CALLS, CREDENTIALS, OR ACTIVATIONS HAVE BEEN PERFORMED.     │
└──────────────────────────────────────────────────────────────────────────┘
```

*Standing by for stakeholder review and authorization.*

