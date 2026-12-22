"""Security utilities: dashboard auth tokens, constant-time checks, and SSRF validation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import time
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, status

from backend.config import Settings, get_settings

SESSION_COOKIE_NAME = "bms_monitor_session"

ALLOWED_BMS_HOSTS = frozenset(
    {
        "in.bookmyshow.com",
        "bookmyshow.com",
        "www.bookmyshow.com",
    }
)


def _sign_payload(payload_b64: str, secret_key: str) -> str:
    mac = hmac.new(secret_key.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256)
    return base64.urlsafe_b64encode(mac.digest()).decode("ascii").rstrip("=")


def create_session_token(username: str, secret_key: str, ttl_hours: int = 24) -> str:
    """Create a signed HMAC-SHA256 session token with expiration."""
    exp = int(time.time()) + max(1, ttl_hours) * 3600
    raw = f"{username}:{exp}".encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = _sign_payload(payload_b64, secret_key)
    return f"{payload_b64}.{sig}"


def verify_session_token(token: str, secret_key: str) -> str | None:
    """Verify signature and expiration; returns username if valid."""
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    payload_b64, sig = parts
    expected_sig = _sign_payload(payload_b64, secret_key)
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        username, exp_str = raw.rsplit(":", 1)
        if int(exp_str) < int(time.time()):
            return None
        return username
    except Exception:
        return None


def verify_credentials(username: str, password: str, settings: Settings) -> bool:
    """Constant-time verification of dashboard login credentials."""
    expected_user = settings.dashboard_username
    expected_pass, _ = settings.effective_dashboard_password()
    user_ok = hmac.compare_digest(username.encode("utf-8"), expected_user.encode("utf-8"))
    pass_ok = hmac.compare_digest(password.encode("utf-8"), expected_pass.encode("utf-8"))
    return user_ok and pass_ok


def _check_basic_auth(auth_header: str, settings: Settings) -> str | None:
    if not auth_header.lower().startswith("basic "):
        return None
    try:
        encoded = auth_header[6:].strip()
        decoded = base64.b64decode(encoded).decode("utf-8")
        username, password = decoded.split(":", 1)
        if verify_credentials(username, password, settings):
            return username
    except Exception:
        return None
    return None


def get_current_user_optional(request: Request, settings: Settings = Depends(get_settings)) -> str | None:
    if not settings.dashboard_auth_enabled:
        return "local"
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME, "")
    user = verify_session_token(cookie_token, settings.effective_secret_key())
    if user:
        return user
    auth_header = request.headers.get("Authorization", "")
    if auth_header:
        return _check_basic_auth(auth_header, settings)
    return None


def require_auth(request: Request, settings: Settings = Depends(get_settings)) -> str:
    """FastAPI dependency enforcing dashboard authentication."""
    user = get_current_user_optional(request, settings)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in to the dashboard.",
            headers={"WWW-Authenticate": 'Basic realm="BookMyShow Monitor"'},
        )
    return user


def validate_safe_bms_url(url: str) -> str:
    """Validate that a URL is an HTTPS BookMyShow URL with no SSRF vectors."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    if any(ch in cleaned for ch in ("\r", "\n", "\t", " ")):
        raise ValueError("URL must not contain whitespace or control characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("Only HTTPS BookMyShow URLs are allowed.")
    if parsed.username or parsed.password:
        raise ValueError("URLs must not contain embedded credentials.")
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if hostname not in ALLOWED_BMS_HOSTS:
        allowed_list = ", ".join(sorted(ALLOWED_BMS_HOSTS))
        raise ValueError(f"Unsupported host '{hostname}'. Allowed hosts: {allowed_list}")
    if parsed.port not in (None, 443):
        raise ValueError("Non-standard ports are not allowed for BookMyShow URLs.")
    return cleaned


def validate_safe_ntfy_server_url(url: str) -> str:
    """Validate ntfy server URL to prevent SSRF to cloud metadata / private networks."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("ntfy server URL cannot be empty.")
    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise ValueError("ntfy server URL must use https:// (or http:// for self-hosted).")
    if parsed.username or parsed.password:
        raise ValueError("ntfy server URL must not contain embedded credentials.")
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise ValueError("ntfy server URL must include a valid hostname.")

    # Block cloud metadata endpoints and link-local / unspecified addresses
    blocked_hosts = {"169.254.169.254", "metadata.google.internal", "metadata.oraclecloud.com"}
    if hostname in blocked_hosts:
        raise ValueError("Access to cloud metadata endpoints is forbidden.")
    try:
        ip = ipaddress.ip_address(hostname)
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            raise ValueError("Disallowed IP address for ntfy server URL.")
        if scheme == "http" and not (ip.is_loopback or ip.is_private):
            raise ValueError("Public ntfy servers must use HTTPS.")
    except ValueError as exc:
        if "Disallowed" in str(exc) or "HTTPS" in str(exc):
            raise
        # hostname is a domain name, not an IP literal
        if scheme == "http" and hostname not in ("localhost", "ntfy"):
            raise ValueError("Remote ntfy servers must use HTTPS.")
    return cleaned


def sanitize_header_value(value: str, max_len: int = 200) -> str:
    """Strip CR/LF characters to prevent HTTP header injection."""
    return (value or "").replace("\r", " ").replace("\n", " ").strip()[:max_len]
