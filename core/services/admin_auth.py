"""
Stateless, zero-database authentication for the Exam Buddy Admin Portal.

Uses Django's cryptographic TimestampSigner with an HttpOnly cookie so no
database, session table, or auth table is required.
Includes cache-backed failed-login rate limiting / lockout to prevent brute force.
Fails closed when ADMIN_USERNAME or ADMIN_PASSWORD is not configured.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.shortcuts import redirect

_signer = TimestampSigner(salt="exam-buddy-admin-portal-v1")


def is_admin_auth_configured() -> bool:
    return bool(settings.ADMIN_USERNAME and settings.ADMIN_PASSWORD)


def verify_admin_credentials(username: str, password: str) -> bool:
    if not is_admin_auth_configured():
        return False
    user_ok = hmac.compare_digest(username.strip(), settings.ADMIN_USERNAME)
    pass_ok = hmac.compare_digest(password, settings.ADMIN_PASSWORD)
    return user_ok and pass_ok


def get_client_ip(request) -> str:
    if getattr(settings, "ADMIN_TRUST_X_FORWARDED_FOR", False):
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if xff:
            return xff.split(",")[0].strip()
    return (request.META.get("REMOTE_ADDR") or "unknown").strip()


def _lockout_cache_key(client_ip: str) -> str:
    digest = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()[:24]
    return f"exam_buddy:admin_login_attempts:{digest}"


def get_login_lockout_remaining(request) -> int:
    """Return remaining lockout seconds for the caller IP, or 0 if not locked out."""
    key = _lockout_cache_key(get_client_ip(request))
    record = cache.get(key)
    if not isinstance(record, dict):
        return 0
    locked_until = float(record.get("locked_until", 0.0))
    remaining = int(locked_until - time.time())
    return remaining if remaining > 0 else 0


def record_failed_login(request) -> tuple[int, int]:
    """
    Record a failed admin login attempt for the caller IP.
    Returns (attempts_remaining_before_lockout, lockout_seconds_if_locked).
    """
    max_attempts = max(1, int(getattr(settings, "ADMIN_MAX_LOGIN_ATTEMPTS", 5)))
    lockout_seconds = max(30, int(getattr(settings, "ADMIN_LOCKOUT_SECONDS", 900)))
    key = _lockout_cache_key(get_client_ip(request))

    record = cache.get(key)
    count = int(record.get("count", 0)) if isinstance(record, dict) else 0
    count += 1

    if count >= max_attempts:
        locked_until = time.time() + lockout_seconds
        cache.set(key, {"count": count, "locked_until": locked_until}, timeout=lockout_seconds)
        return 0, lockout_seconds

    cache.set(key, {"count": count, "locked_until": 0.0}, timeout=lockout_seconds)
    return max_attempts - count, 0


def clear_failed_logins(request) -> None:
    key = _lockout_cache_key(get_client_ip(request))
    cache.delete(key)


def create_admin_token(username: str) -> str:
    return _signer.sign(username)


def get_authenticated_admin(request) -> str | None:
    if not is_admin_auth_configured():
        return None
    token = request.COOKIES.get(settings.ADMIN_COOKIE_NAME, "")
    if not token:
        return None
    try:
        username = _signer.unsign(token, max_age=settings.ADMIN_SESSION_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if hmac.compare_digest(username, settings.ADMIN_USERNAME):
        return username
    return None


def set_admin_cookie(response, username: str) -> None:
    token = create_admin_token(username)
    response.set_cookie(
        key=settings.ADMIN_COOKIE_NAME,
        value=token,
        max_age=settings.ADMIN_SESSION_MAX_AGE,
        httponly=True,
        samesite="Lax",
        secure=bool(getattr(settings, "ADMIN_COOKIE_SECURE", not settings.DEBUG)),
    )


def clear_admin_cookie(response) -> None:
    response.delete_cookie(settings.ADMIN_COOKIE_NAME, samesite="Lax")


def admin_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        admin_user = get_authenticated_admin(request)
        if not admin_user:
            return redirect("core:admin_login")
        request.admin_user = admin_user
        return view_func(request, *args, **kwargs)

    return wrapper
