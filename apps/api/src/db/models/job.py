import uuid
from typing import Optional
from sqlalchemy import String, Integer, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class Job(Base, TimestampMixin):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(
        String(36), 
        primary_key=True, 
        default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    
    # Task category: INGEST, PROXY, WAVEFORM, TRANSCRIBE, SILENCE_DETECT, RENDER
    task_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    
    # Status: queued, processing, completed, failed, cancelled
    status: Mapped[str] = mapped_column(String(50), default="queued", index=True)
    progress_percentage: Mapped[int] = mapped_column(Integer, default=0)
    
    result_data: Mapped[dict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str] = mapped_column(String(1000), nullable=True)

    project = relationship("Project", back_populates="jobs")

