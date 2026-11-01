from typing import Optional
import uuid
from sqlalchemy import String, Integer, Float, BigInteger, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class Asset(Base, TimestampMixin):
    __tablename__ = "assets"

    id: Mapped[str] = mapped_column(
        String(36), 
        primary_key=True, 
        default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    project_id: Mapped[Optional[str]] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, index=True)
    
    # Original raw asset location
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    
    # Proxy and analysis artifacts
    proxy_storage_key: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    thumbnail_storage_key: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    waveform_storage_key: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    transcript_storage_key: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    
    # Technical specs extracted via ffprobe
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    width: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    height: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    fps: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    video_codec: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    audio_codec: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    audio_sample_rate: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    
    # Status: pending_upload, processing, ready, failed
    status: Mapped[str] = mapped_column(String(50), default="pending_upload", index=True)
    error_message: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    
    # Deep analysis metadata (scenes, silence ranges, full ffprobe payload)
    technical_metadata: Mapped[dict] = mapped_column(JSON, default=dict)

    owner = relationship("User", back_populates="assets")
    project = relationship("Project", back_populates="assets")

