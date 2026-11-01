import uuid
from sqlalchemy import String, Integer, Float, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class Timeline(Base, TimestampMixin):
    __tablename__ = "timelines"

    id: Mapped[str] = mapped_column(
        String(36), 
        primary_key=True, 
        default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    
    # Complete canonical timeline DSL structure (tracks, clips, cues, canvas)
    tracks_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    
    # Change note (e.g. "Initial import", "Silence removed via AI", "User manual edit")
    change_summary: Mapped[str] = mapped_column(String(500), default="Timeline update")

    project = relationship("Project", back_populates="timelines")

