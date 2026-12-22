"""Dashboard authentication endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status

from backend.config import Settings, get_settings
from backend.models.schemas import LoginRequest
from backend.security import (
    SESSION_COOKIE_NAME,
    create_session_token,
    get_current_user_optional,
    verify_credentials,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me")
def auth_status(
    user: str | None = Depends(get_current_user_optional),
    settings: Settings = Depends(get_settings),
) -> dict:
    _, is_ephemeral = settings.effective_dashboard_password()
    return {
        "authenticated": bool(user),
        "auth_enabled": settings.dashboard_auth_enabled,
        "username": user,
        "ephemeral_password_in_use": is_ephemeral and settings.dashboard_auth_enabled,
    }


@router.post("/login")
def login(
    payload: LoginRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> dict:
    if not settings.dashboard_auth_enabled:
        return {"ok": True, "username": "local", "auth_enabled": False}

    if not verify_credentials(payload.username, payload.password, settings):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    token = create_session_token(
        username=payload.username,
        secret_key=settings.effective_secret_key(),
        ttl_hours=settings.session_ttl_hours,
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return {"ok": True, "username": payload.username}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}
