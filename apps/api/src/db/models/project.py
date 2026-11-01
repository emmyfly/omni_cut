import uuid
from sqlalchemy import String, Integer, Float, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class Project(Base, TimestampMixin):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(
        String(36), 
        primary_key=True, 
        default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="Untitled Project")
    description: Mapped[str] = mapped_column(String(1000), nullable=True)
    
    # Canvas Defaults
    target_width: Mapped[int] = mapped_column(Integer, default=1920)
    target_height: Mapped[int] = mapped_column(Integer, default=1080)
    target_fps: Mapped[float] = mapped_column(Float, default=30.0)
    aspect_ratio: Mapped[str] = mapped_column(String(20), default="16:9")
    
    active_timeline_id: Mapped[str] = mapped_column(String(36), nullable=True)

    owner = relationship("User", back_populates="projects")
    assets = relationship("Asset", back_populates="project", cascade="all, delete-orphan")
    timelines = relationship("Timeline", back_populates="project", cascade="all, delete-orphan")
    jobs = relationship("Job", back_populates="project", cascade="all, delete-orphan")
    edit_plans = relationship("EditPlan", back_populates="project", cascade="all, delete-orphan")
    exports = relationship("Export", back_populates="project", cascade="all, delete-orphan")

