from typing import Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from apps.api.src.db.models.usage import UsageRecord


# Benchmark pricing parameters (African market & cloud compute rates)
# Exchange rate benchmark: ~1 USD = 1,450 NGN
BENCHMARK_RATES = {
    "rendering_per_sec_ngn": 0.085,       # ~₦5.10 per 60s of 1080p render
    "rendering_per_sec_usd": 0.00006,
    "ai_analysis_per_sec_ngn": 0.165,     # ~₦9.90 per 60s of AI STT / visual understanding
    "ai_analysis_per_sec_usd": 0.000115,
    "storage_per_mb_month_ngn": 0.03,     # ~₦30 per GB/month
    "storage_per_mb_month_usd": 0.000021
}


class UsageService:
    @classmethod
    def estimate_cost(
        cls,
        operation_type: str,
        duration_seconds: float = 0.0,
        file_size_bytes: int = 0,
        resolution: str = "1080p"
    ) -> Dict[str, Any]:
        """
        Calculates transparent estimates for costly operations before execution.
        """
        dur = max(0.0, float(duration_seconds))
        size_mb = max(0.0, float(file_size_bytes) / (1024 * 1024))
        res_multiplier = 1.5 if "4k" in resolution.lower() else (0.75 if "720" in resolution else 1.0)

        ngn_cost = 0.0
        usd_cost = 0.0
        est_proc_time = 0.0
        details = {}

        if operation_type in ["render", "rendering", "export"]:
            ngn_cost = dur * BENCHMARK_RATES["rendering_per_sec_ngn"] * res_multiplier
            usd_cost = dur * BENCHMARK_RATES["rendering_per_sec_usd"] * res_multiplier
            # FFmpeg render typically runs around 0.5x to 1.0x real-time depending on transitions
            est_proc_time = round(dur * 0.45, 1)
            details = {
                "duration_seconds": dur,
                "resolution": resolution,
                "estimated_render_seconds": est_proc_time,
                "rate_description": f"₦{BENCHMARK_RATES['rendering_per_sec_ngn']*60:.2f} per minute of video"
            }
        elif operation_type in ["ai_analysis", "transcription", "scene_detection"]:
            ngn_cost = dur * BENCHMARK_RATES["ai_analysis_per_sec_ngn"]
            usd_cost = dur * BENCHMARK_RATES["ai_analysis_per_sec_usd"]
            # Faster-Whisper runs ~4x real-time on GPU, ~1x on CPU
            est_proc_time = round(dur * 0.25, 1)
            details = {
                "media_duration_seconds": dur,
                "estimated_processing_seconds": est_proc_time,
                "rate_description": f"₦{BENCHMARK_RATES['ai_analysis_per_sec_ngn']*60:.2f} per minute of audio"
            }
        elif operation_type in ["upload", "storage"]:
            ngn_cost = size_mb * BENCHMARK_RATES["storage_per_mb_month_ngn"]
            usd_cost = size_mb * BENCHMARK_RATES["storage_per_mb_month_usd"]
            details = {
                "size_mb": round(size_mb, 2),
                "monthly_storage_rate": f"₦{BENCHMARK_RATES['storage_per_mb_month_ngn']*1024:.2f} per GB/month"
            }

        return {
            "operation_type": operation_type,
            "estimated_cost_ngn": round(ngn_cost, 2),
            "estimated_cost_usd": round(usd_cost, 4),
            "currency_primary": "NGN",
            "currency_secondary": "USD",
            "estimated_processing_time_sec": est_proc_time,
            "details": details,
            "transparency_note": "Estimates based on measured compute & storage consumption. No hidden fees."
        }

    @classmethod
    async def record_usage(
        cls,
        db: AsyncSession,
        user_id: str,
        event_type: str,
        resource_amount: float,
        unit: str,
        project_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None
    ) -> UsageRecord:
        """
        Records an atomic usage event in the database for transparent creator reporting.
        """
        # Calculate cost
        est = cls.estimate_cost(
            operation_type=event_type,
            duration_seconds=resource_amount if unit == "seconds" else 0.0,
            file_size_bytes=int(resource_amount) if unit == "bytes" else 0
        )

        record = UsageRecord(
            user_id=user_id,
            project_id=project_id,
            event_type=event_type,
            resource_amount=resource_amount,
            unit=unit,
            estimated_cost_ngn=est["estimated_cost_ngn"],
            estimated_cost_usd=est["estimated_cost_usd"],
            details=details or {}
        )
        db.add(record)
        await db.commit()
        await db.refresh(record)
        return record

    @classmethod
    async def get_user_summary(
        cls,
        db: AsyncSession,
        user_id: str
    ) -> Dict[str, Any]:
        """
        Aggregates usage totals for the user account.
        """
        stmt = select(
            UsageRecord.event_type,
            func.sum(UsageRecord.resource_amount).label("total_resource"),
            func.sum(UsageRecord.estimated_cost_ngn).label("total_ngn"),
            func.sum(UsageRecord.estimated_cost_usd).label("total_usd"),
            func.count(UsageRecord.id).label("events_count")
        ).where(UsageRecord.user_id == user_id).group_by(UsageRecord.event_type)

        res = await db.execute(stmt)
        rows = res.all()

        breakdown = {}
        total_ngn = 0.0
        total_usd = 0.0

        for row in rows:
            event_type = row.event_type
            tot_res = float(row.total_resource or 0.0)
            ngn = float(row.total_ngn or 0.0)
            usd = float(row.total_usd or 0.0)
            total_ngn += ngn
            total_usd += usd
            breakdown[event_type] = {
                "total_units": tot_res,
                "events_count": row.events_count,
                "cost_ngn": round(ngn, 2),
                "cost_usd": round(usd, 4)
            }

        return {
            "user_id": user_id,
            "total_estimated_cost_ngn": round(total_ngn, 2),
            "total_estimated_cost_usd": round(total_usd, 4),
            "breakdown": breakdown
        }

