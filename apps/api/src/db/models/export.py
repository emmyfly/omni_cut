import uuid
from sqlalchemy import String, Integer, Float, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class Export(Base, TimestampMixin):
    __tablename__ = "exports"

    id: Mapped[str] = mapped_column(
        String(36), 
        primary_key=True, 
        default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    timeline_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    width: Mapped[int] = mapped_column(Integer, default=1920)
    height: Mapped[int] = mapped_column(Integer, default=1080)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    file_size_mb: Mapped[float] = mapped_column(Float, default=0.0)
    
    # Status: queued, rendering, ready, failed
    status: Mapped[str] = mapped_column(String(50), default="queued", index=True)
    error_message: Mapped[str] = mapped_column(String(1000), nullable=True)

    project = relationship("Project", back_populates="exports")

