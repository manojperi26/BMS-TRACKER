"""ntfy push notification sender for the existing ntfy Android app."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from backend.security import sanitize_header_value, validate_safe_ntfy_server_url

logger = logging.getLogger(__name__)


@dataclass
class NotificationResult:
    ok: bool
    channel: str
    status: str  # SENT | FAILED | SKIPPED
    error_detail: str = ""


def build_ntfy_request(
    server_url: str,
    topic: str,
    title: str,
    message: str,
    priority: int = 5,
    action_url: str = "",
    tags: list[str] | None = None,
    token: str = "",
) -> tuple[str, dict[str, str], bytes]:
    """Build (endpoint_url, headers, utf8_body) matching the ntfy HTTP publishing spec."""
    safe_server = validate_safe_ntfy_server_url(server_url)
    clean_topic = (topic or "").strip().strip("/")
    if not clean_topic or any(c in clean_topic for c in (" ", "/", "\r", "\n")):
        raise ValueError("Invalid ntfy topic name. Use letters, numbers, hyphens, or underscores.")

    endpoint = f"{safe_server}/{clean_topic}"
    prio = str(max(1, min(5, int(priority or 5))))

    headers: dict[str, str] = {
        "Title": sanitize_header_value(title, max_len=180),
        "Priority": prio,
        "Content-Type": "text/plain; charset=utf-8",
    }

    if tags:
        headers["Tags"] = sanitize_header_value(",".join(tags), max_len=120)

    if action_url and action_url.startswith("https://"):
        safe_link = sanitize_header_value(action_url, max_len=1000)
        headers["Click"] = safe_link
        # Native ntfy action button opening BookMyShow directly in browser/app
        headers["Actions"] = f"view, Open in BookMyShow, {safe_link}"

    if token and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"

    return endpoint, headers, message.encode("utf-8")


async def send_ntfy_notification(
    server_url: str,
    topic: str,
    title: str,
    message: str,
    priority: int = 5,
    action_url: str = "",
    tags: list[str] | None = None,
    token: str = "",
    timeout_seconds: int = 12,
) -> NotificationResult:
    """Send a high-priority push notification via ntfy."""
    if not (topic or "").strip():
        return NotificationResult(
            ok=False,
            channel="ntfy",
            status="SKIPPED",
            error_detail="ntfy topic is not configured.",
        )

    try:
        endpoint, headers, body = build_ntfy_request(
            server_url=server_url,
            topic=topic,
            title=title,
            message=message,
            priority=priority,
            action_url=action_url,
            tags=tags,
            token=token,
        )
    except ValueError as exc:
        return NotificationResult(ok=False, channel="ntfy", status="FAILED", error_detail=str(exc))

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.post(endpoint, headers=headers, content=body)
            if 200 <= resp.status_code < 300:
                logger.info("ntfy alert delivered to topic '%s' (HTTP %s)", topic, resp.status_code)
                return NotificationResult(ok=True, channel="ntfy", status="SENT")
            err = f"ntfy server returned HTTP {resp.status_code}: {resp.text[:250]}"
            logger.error("ntfy delivery failed: %s", err)
            return NotificationResult(ok=False, channel="ntfy", status="FAILED", error_detail=err)
    except Exception as exc:
        err = f"ntfy network error: {exc}"
        logger.error("ntfy delivery failed: %s", err)
        return NotificationResult(ok=False, channel="ntfy", status="FAILED", error_detail=err)
