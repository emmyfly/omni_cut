import uuid
from typing import Optional
from sqlalchemy import String, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class BrandProfile(Base, TimestampMixin):
    __tablename__ = "brand_profiles"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True
    )
    brand_name: Mapped[str] = mapped_column(String(255), nullable=False)
    logo_asset_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True
    )
    primary_color: Mapped[str] = mapped_column(String(20), default="#008751")  # Nigerian Green default
    secondary_color: Mapped[str] = mapped_column(String(20), default="#FFFFFF")
    accent_color: Mapped[str] = mapped_column(String(20), default="#FFD700")
    font_family: Mapped[str] = mapped_column(String(100), default="Inter")
    intro_asset_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True
    )
    outro_asset_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("assets.id", ondelete="SET NULL"),
        nullable=True
    )

    owner = relationship("User", backref="brand_profiles")

