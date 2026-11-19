from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from apps.api.src.db.session import get_db
from apps.api.src.db.models.user import User
from apps.api.src.schemas.auth import UserCreate, UserLogin, UserResponse, Token
from apps.api.src.core.security import verify_password, get_password_hash, create_access_token, get_current_user, is_guest, GUEST_EMAIL, create_media_token, MEDIA_TOKEN_TTL
from apps.api.src.core.rate_limit import rate_limit_auth, login_throttle

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=UserResponse, dependencies=[Depends(rate_limit_auth)])
async def register(user_in: UserCreate, db: AsyncSession = Depends(get_db)):
    if len(user_in.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long."
        )

    stmt = select(User).where(User.email == user_in.email)
    result = await db.execute(stmt)
    if result.scalar_one_or_none() or (user_in.email or "").lower() == GUEST_EMAIL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email already exists."
        )
    user = User(
        email=user_in.email,
        hashed_password=get_password_hash(user_in.password),
        full_name=user_in.full_name,
        tier="free"
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


@router.post("/login", response_model=Token, dependencies=[Depends(rate_limit_auth)])
async def login(credentials: UserLogin, db: AsyncSession = Depends(get_db)):
    # Throttle per account first, so guessing cannot be spread over many IPs. The response is the same
    # whether or not the account exists.
    login_throttle.check(credentials.email)

    stmt = select(User).where(User.email == credentials.email)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()
    # The shared guest identity is never a loginable account.
    if not user or is_guest(user) or not verify_password(credentials.password, user.hashed_password):
        login_throttle.record_failure(credentials.email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    login_throttle.reset(credentials.email)
    token = create_access_token(data={"sub": user.id, "email": user.email})
    return Token(access_token=token, token_type="bearer", user_id=user.id, email=user.email)


@router.get("/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user)):
    return current_user



@router.post("/media-token")
async def issue_media_token(current_user: User = Depends(get_current_user)):
    """
    Short-lived token to append as ?access_token= on media URLs (video/image tags cannot send
    an Authorization header). Not accepted anywhere else.
    """
    return {
        "access_token": create_media_token(current_user.id),
        "expires_in": int(MEDIA_TOKEN_TTL.total_seconds()),
    }
