import uuid
from datetime import datetime
from sqlalchemy import String, Float, ForeignKey, JSON, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from apps.api.src.db.base import Base, TimestampMixin


class PaymentTransaction(Base, TimestampMixin):
    __tablename__ = "payment_transactions"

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
    provider: Mapped[str] = mapped_column(String(30), nullable=False)  # "paystack" | "flutterwave"
    reference: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), default="NGN", nullable=False)
    plan_tier: Mapped[str] = mapped_column(String(50), nullable=False)  # "creator_pro" | "studio"
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True)  # "pending" | "success" | "failed"
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)

    user = relationship("User", backref="payment_transactions")

