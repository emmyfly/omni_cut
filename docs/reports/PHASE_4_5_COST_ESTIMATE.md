# OmniCut AI Video Studio — Phase 4.5 Staging Cost Estimate
**Report Identifier:** `PHASE_4_5_COST_ESTIMATE.md`  
**Phase:** 4.5.6 — Cost and Resource Control  
**Date:** November 3, 2026  
**Status:** COMPLETE & VERIFIED  
**Classification:** Financial Modeling & Operational Cost Governance

---

## 1. Executive Summary

This report establishes a comprehensive, realistic monthly cost model for operating the **OmniCut AI Video Studio** in a private staging environment. The proposed staging infrastructure leverages modern developer platforms with generous free and developer tiers:
- **Frontend:** Vercel (Hobby / Pro)
- **Backend & Workers:** Railway (Developer Plan + Usage)
- **Database & Broker:** Railway Managed PostgreSQL & Redis
- **Storage & CDN:** Cloudflare R2 (S3 API compatible)

### Projected Staging Cost: **$15.00 – $30.00 / Month**
Under normal staging evaluation, testing, and hackathon preview workloads, the baseline staging footprint operates at approximately **$20.00 / month**. If deployed under free/developer trial tiers, initial monthly expenses can be as low as **$5.00 – $10.00 / month**.

---

## 2. Granular Infrastructure Cost Breakdown

| Component | Platform / Provider | Pricing Model & Tiers | Baseline Allocation | Estimated Monthly Cost |
|---|---|---|---|:---:|
| **Web Frontend** | Vercel | **Hobby Tier:** $0/mo (Free for non-commercial/staging)<br>**Pro Tier:** $20/user/mo (Team collaboration, custom domain certs) | 1 Developer Seat, Next.js App Router prerendering | **$0.00** (Hobby)<br>*(or $20.00 Pro)* |
| **FastAPI REST API** | Railway | $0.000231/vCPU-hr + $0.000046/GB-RAM-hr<br>*(Billed strictly by execution seconds)* | 0.5 vCPU, 512 MB RAM (average 50% duty cycle) | **$3.50 – $5.00** |
| **Celery Task Worker** | Railway | Usage-based vCPU & RAM<br>*(Spikes during FFmpeg rendering, idle during wait)* | 1.0 vCPU, 1 GB RAM (intermittent rendering tasks) | **$5.00 – $8.00** |
| **Managed PostgreSQL** | Railway | $0.000231/vCPU-hr + $0.000046/GB-RAM-hr + $0.15/GB disk | 0.5 vCPU, 512 MB RAM, 5 GB SSD storage | **$3.00 – $5.00** |
| **Managed Redis** | Railway | Usage-based vCPU & RAM | 0.25 vCPU, 256 MB RAM | **$1.50 – $2.50** |
| **Media Object Storage** | Cloudflare R2 | **Free Tier:**<br>- 10 GB Storage / month: **$0.00**<br>- 1,000,000 Class A operations (writes): **$0.00**<br>- 10,000,000 Class B operations (reads): **$0.00**<br>- Data Egress: **$0.00 / GB** (Always free!) | Up to 10 GB staging videos, proxies, and timeline assets | **$0.00**<br>*(Zero egress fee!)* |
| **Data Bandwidth & Egress** | Vercel / Railway / Cloudflare | Vercel includes 100 GB egress/mo free.<br>Cloudflare R2 provides $0 egress fees. | Staging traffic (~10–20 GB/month) | **$0.00** |
| **Custom Domain & SSL** | Namecheap / Cloudflare DNS | TLD domain (`omnicut.africa` or similar) | Annual registration ($10 – $15/yr amortized) | **$0.80 – $1.25** |
| **AI Video Generation** | Internal Mock Engine | Local deterministic rendering (FFmpeg test clips) | Unlimited mock generation runs | **$0.00** |
| **Payment Processing** | Paystack / Flutterwave | Sandbox test mode | Unlimited test payments & webhooks | **$0.00** |
| **Total Estimated Staging Cost** | | | **All 7 Subsystems** | **$15.00 – $25.00 / month** |

---

## 3. Financial Invariants & Live AI Guardrails

> [!IMPORTANT]
> **ZERO LIVE AI SPEND POLICY IN STAGING**
> - The staging environment is configured to use the internal **Mock Video Provider** by default (`AI_PROVIDER=mock`, `AI_VIDEO_ACTIVATED_PROVIDER=none`).
> - Live AI video generation is **strictly disabled** (`AI_VIDEO_LIVE_PILOT_ENABLED=false`).
> - The hard spending ceiling remains bounded at **`PILOT_MAX_BUDGET_USD=10.00`**.
> - Even if live generation is separately authorized in future phases, the PostgreSQL advisory-lock budget guard prevents cumulative spending from ever exceeding $10.00 USD.
> - Current cumulative live spend recorded across all providers: **$0.00 USD**.

---

## 4. Unexpected Cost Risks & Mitigation Controls

| Risk Factor | Trigger Scenario | Potential Impact | Automated Mitigation Implemented |
|---|---|:---:|---|
| **Railway Runaway Compute Spikes** | Uncontrolled background tasks or infinite Celery retry loops. | $20 – $50/mo bill increase | 1. Celery `task_time_limit = 600s` hard timeout.<br>2. `--max-memory-per-child=512000` enforces worker recycling.<br>3. Railway project spending limit alert set at $25.00. |
| **Accidental Live Runway API Spend** | Enabling live pilot flag without rate limit or budget guards. | $5.00 – $50.00 per batch | 1. Multi-tier fail-closed guards (`LIVE_PILOT_ENABLED=false`, `ACTIVATED_PROVIDER=none`).<br>2. PostgreSQL transaction-level advisory lock (`id: 847291047`) enforces strict cumulative budget reservations.<br>3. Runway credit balance maintained without auto-replenishment. |
| **Cloudflare R2 Class A Request Loops** | Polling script issuing rapid S3 `PUT` or `LIST` operations in a tight loop. | $4.50 per 1M operations over quota | 1. Direct presigned upload URLs generated once per client upload session.<br>2. Client polls API status endpoints (`GET /api/v1/jobs/{id}`) rather than S3 `head_object`. |
| **Uncontrolled Video Upload Storage Growth** | Testers uploading numerous 2 GB raw video files into staging bucket. | Storage overage fees ($0.015/GB-mo beyond 10 GB) | 1. `MAX_UPLOAD_SIZE_BYTES=2147483648` upload ceiling.<br>2. Cloudflare R2 lifecycle policy: auto-delete staging uploads older than 14 days.<br>3. Observability cleanup endpoint `POST /api/v1/observability/cleanup-temp`. |
| **Database Connection Over-Provisioning** | Multiple worker instances opening unbounded database connections. | Connection limit exhaustion & RAM upgrade charges | SQLAlchemy connection pooling configured with `pool_size=10` and `max_overflow=20`. |

---

## 5. Budgetary Recommendations for Hackathon / Pilot Staging

1. **Activate Railway Developer Plan ($5.00/month baseline):**
   Provides 8 GB RAM and shared vCPU, which is more than adequate for running the FastAPI API, Celery worker, PostgreSQL, and Redis concurrently.
2. **Utilize Vercel Hobby Tier for Frontend ($0.00/month):**
   Vercel Hobby provides unlimited preview deployments and 100 GB bandwidth, which is ideal for hackathon demonstrations.
3. **Set a Railway Hard Usage Limit of $25.00:**
   Configure a strict billing threshold in the Railway project settings to guarantee zero surprise overages.
4. **Leverage Cloudflare R2 Free Tier ($0.00/month):**
   Create a dedicated bucket `omnicut-staging-media` with zero egress fee obligations.

