import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
import bcrypt
from jose import JWTError, jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from apps.api.src.core.config import settings
from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_V1_STR}/auth/login", auto_error=False)

# Shared identity used for anonymous sessions in development/staging. It is a data owner only:
# it has no usable password, cannot log in and never carries admin privileges.
GUEST_EMAIL = "dev@omnicut.africa"


def guest_mode_allowed() -> bool:
    """Anonymous (guest) access exists only when authentication is not required."""
    return not settings.REQUIRE_AUTH and settings.ENVIRONMENT != "production"


def is_guest(user: Optional[User]) -> bool:
    return user is not None and (user.email or "").lower() == GUEST_EMAIL


def is_admin(user: Optional[User]) -> bool:
    """Admin privilege check; the shared guest account is never an admin, whatever its DB flags say."""
    if user is None or is_guest(user):
        return False
    return bool(getattr(user, "is_superuser", False)) or (getattr(user, "tier", None) or "").lower() == "admin"


async def get_or_create_guest_user(db: AsyncSession) -> User:
    stmt = select(User).where(User.email == GUEST_EMAIL)
    user = (await db.execute(stmt)).scalar_one_or_none()
    if user:
        return user
    user = User(
        email=GUEST_EMAIL,
        # Random, never disclosed: bcrypt-hashed so the row looks normal, but nobody can know it.
        hashed_password=get_password_hash(secrets.token_urlsafe(32)),
        full_name="OmniCut Creator",
        tier="pro",
        is_superuser=False,
    )
    db.add(user)
    try:
        await db.commit()
        await db.refresh(user)
    except Exception:
        await db.rollback()
        user = (await db.execute(stmt)).scalar_one_or_none()
    return user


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


MEDIA_TOKEN_TYPE = "media"
MEDIA_TOKEN_TTL = timedelta(minutes=15)


def create_media_token(user_id: str) -> str:
    """
    Short-lived token for <video>/<img> URLs, which cannot send an Authorization header.
    It is only honoured as a query parameter on media endpoints, never as a login token.
    """
    return create_access_token({"sub": user_id, "typ": MEDIA_TOKEN_TYPE}, expires_delta=MEDIA_TOKEN_TTL)


def _credentials_exception() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _load_user_from_token(token: str, db: AsyncSession, *, media: bool) -> Optional[User]:
    """
    Decodes a token and loads its user. `media` selects the token kind: login tokens are
    rejected where a media token is expected and vice versa.
    """
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except JWTError:
        return None
    user_id = payload.get("sub")
    if user_id is None or (payload.get("typ") == MEDIA_TOKEN_TYPE) != media:
        return None
    return (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()


async def _resolve_user(token: Optional[str], db: AsyncSession, *, media: bool = False) -> User:
    if not token:
        # Strict mode: reject missing token in production or when REQUIRE_AUTH is set
        if not guest_mode_allowed():
            raise _credentials_exception()
        return await get_or_create_guest_user(db)
    user = await _load_user_from_token(token, db, media=media)
    if user is None:
        raise _credentials_exception()
    return user


async def _resolve_optional_user(token: Optional[str], db: AsyncSession, *, media: bool = False) -> Optional[User]:
    if not token:
        if guest_mode_allowed():
            return await get_or_create_guest_user(db)
        return None
    return await _load_user_from_token(token, db, media=media)


async def get_current_user(
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> User:
    return await _resolve_user(token, db)


async def get_optional_user(
    token: Optional[str] = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    """Authenticated user if a valid token is provided; the guest where guest mode is allowed; otherwise None."""
    return await _resolve_optional_user(token, db)


def _media_credentials(request: Request, header_token: Optional[str] = Depends(oauth2_scheme)):
    """(token, is_media_token): a bearer header wins; otherwise a media token from ?access_token=."""
    if header_token:
        return header_token, False
    return request.query_params.get("access_token"), True


async def get_current_user_media(
    creds=Depends(_media_credentials),
    db: AsyncSession = Depends(get_db)
) -> User:
    """Like get_current_user, but media endpoints also accept a short-lived ?access_token=."""
    token, is_media = creds
    return await _resolve_user(token, db, media=is_media)


async def get_optional_user_media(
    creds=Depends(_media_credentials),
    db: AsyncSession = Depends(get_db)
) -> Optional[User]:
    token, is_media = creds
    return await _resolve_optional_user(token, db, media=is_media)


async def require_admin(
    current_user: User = Depends(get_current_user)
) -> User:
    """Enforces admin privilege for maintenance or system observability actions."""
    if not is_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative privileges required"
        )
    return current_user
