from typing import Optional
import uuid
from sqlalchemy import String, ForeignKey, JSON, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class EditPlan(Base, TimestampMixin):
    __tablename__ = "edit_plans"

    id: Mapped[str] = mapped_column(
        String(36), 
        primary_key=True, 
        default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_plan_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    
    user_prompt: Mapped[str] = mapped_column(String(2000), nullable=False)
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    needs_clarification: Mapped[bool] = mapped_column(Boolean, default=False)
    clarification_question: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    
    # Timeline snapshots
    initial_timeline_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    proposed_timeline_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    applied_actions: Mapped[list] = mapped_column(JSON, default=list)
    
    # Status: pending_approval, approved, rejected, expired
    status: Mapped[str] = mapped_column(String(50), default="pending_approval", index=True)

    project = relationship("Project", back_populates="edit_plans")

