import uuid
from typing import Optional
from sqlalchemy import String, Integer, Float, Boolean, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class VideoTemplate(Base, TimestampMixin):
    __tablename__ = "video_templates"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True
    )
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    thumbnail_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    recommended_aspect_ratio: Mapped[str] = mapped_column(String(20), default="9:16")
    recommended_duration_seconds: Mapped[float] = mapped_column(Float, default=15.0)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    placeholders: Mapped[list] = mapped_column(JSON, default=list)  # media and text slots
    tracks_template: Mapped[dict] = mapped_column(JSON, default=dict)  # TimelineData
    brand_overrides_supported: Mapped[bool] = mapped_column(Boolean, default=True)

    creator = relationship("User", backref="created_templates")

