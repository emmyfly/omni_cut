from datetime import datetime, timedelta, timezone
from typing import Optional
import bcrypt
from jose import JWTError, jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from apps.api.src.core.config import settings
from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_V1_STR}/auth/login", auto_error=False)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def get_password_hash(password: str) -> str:
    # bcrypt max password length is 72 bytes
    pwd_bytes = password.encode("utf-8")[:72]
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


async def get_current_user(
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    if not token:
        # Strict mode: Reject missing token in production or when REQUIRE_AUTH is set
        if settings.REQUIRE_AUTH or settings.ENVIRONMENT == "production":
            raise credentials_exception

        # Development / Guest mode: Auto-provision or return default dev user
        stmt = select(User).where(User.email == "dev@omnicut.africa")
        result = await db.execute(stmt)
        dev_user = result.scalar_one_or_none()
        if not dev_user:
            dev_user = User(
                email="dev@omnicut.africa",
                hashed_password=get_password_hash("omnicut123"),
                full_name="OmniCut Creator",
                tier="pro",
                is_superuser=True
            )
            db.add(dev_user)
            try:
                await db.commit()
                await db.refresh(dev_user)
            except Exception:
                await db.rollback()
                stmt = select(User).where(User.email == "dev@omnicut.africa")
                result = await db.execute(stmt)
                dev_user = result.scalar_one_or_none()
        return dev_user

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    if user is None:
        raise credentials_exception
    return user


async def get_optional_user(
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    """Returns authenticated user if valid token provided; returns dev_user in non-production; None in production for guest access."""
    if not token:
        if not settings.REQUIRE_AUTH and settings.ENVIRONMENT != "production":
            stmt = select(User).where(User.email == "dev@omnicut.africa")
            result = await db.execute(stmt)
            return result.scalar_one_or_none()
        return None

    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            return None
    except JWTError:
        return None

    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def require_admin(
    current_user: User = Depends(get_current_user)
) -> User:
    """Enforces admin privilege for maintenance or system observability actions."""
    if not getattr(current_user, "is_superuser", False) and getattr(current_user, "tier", None) != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative privileges required"
        )
    return current_user
