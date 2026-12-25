import hashlib
import hmac
import json
import threading
from datetime import datetime, timedelta, timezone as dt_timezone
from functools import wraps

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.utils import timezone

from .models import ApiRateLimitBucket

_cleanup_lock = threading.Lock()
_last_cleanup_minute = None


def _prune_old_buckets(now):
    global _last_cleanup_minute
    current_minute = int(now.timestamp()) // 60
    if _last_cleanup_minute == current_minute:
        return
    with _cleanup_lock:
        if _last_cleanup_minute != current_minute:
            ApiRateLimitBucket.objects.filter(
                window_start__lt=now - timedelta(days=1)
            ).delete()
            _last_cleanup_minute = current_minute


def consume_rate_limit(scope, identity, limit, window_seconds):
    """Record a request and report whether this fixed-window limit was exceeded."""
    now = timezone.now()
    window_epoch = int(now.timestamp()) // window_seconds * window_seconds
    window_start = datetime.fromtimestamp(window_epoch, tz=dt_timezone.utc)
    identity_hash = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        str(identity).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    with transaction.atomic():
        bucket, _ = ApiRateLimitBucket.objects.get_or_create(
            scope=scope,
            key_hash=identity_hash,
            window_start=window_start,
        )
        ApiRateLimitBucket.objects.filter(pk=bucket.pk).update(
            request_count=F("request_count") + 1
        )
        bucket.refresh_from_db(fields=["request_count"])

    _prune_old_buckets(now)
    return bucket.request_count > limit


def _identity_from_request(request, fields):
    data = request.POST
    if request.content_type and "application/json" in request.content_type:
        try:
            decoded = json.loads(request.body.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            decoded = {}
        data = decoded if isinstance(decoded, dict) else {}

    channel = str(data.get("channel", "")).strip().lower()
    values = []
    for field in fields:
        raw_value = data.get(field, "")
        if field == "purpose" and not raw_value:
            raw_value = "register"
        value = str(raw_value).strip().lower()
        if not value:
            continue
        if field == "target" and channel == "mobile":
            digits = "".join(character for character in value if character.isdigit())
            if digits:
                value = f"mobile:{digits[-10:]}"
        elif field == "identifier" and "@" not in value:
            digits = "".join(character for character in value if character.isdigit())
            if len(digits) >= 7:
                value = f"mobile:{digits[-10:]}"
        values.append(value)
    return ":".join(values)


def rate_limit_api(scope, limits, identity_fields=()):
    """Apply database-backed IP and request-identity limits to JSON POST APIs."""
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if request.method != "POST":
                return view_func(request, *args, **kwargs)

            remote_addr = request.META.get("REMOTE_ADDR", "unknown")
            identity = _identity_from_request(request, identity_fields)
            exceeded = False
            for kind, limit, window_seconds in limits:
                subject = remote_addr if kind == "ip" else identity
                if subject:
                    exceeded = consume_rate_limit(
                        f"{scope}:{kind}:{window_seconds}",
                        subject,
                        limit,
                        window_seconds,
                    ) or exceeded

            if exceeded:
                return JsonResponse(
                    {"ok": False, "error": "Too many requests. Please try again later."},
                    status=429,
                )
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator


def login_rate_limited(request):
    """Throttle credential and OTP attempts on the interactive login form."""
    identifier = (
        request.POST.get("identifier")
        or request.POST.get("college_email")
        or request.POST.get("mobile")
        or "anonymous"
    ).strip().lower()
    if "@" not in identifier:
        digits = "".join(character for character in identifier if character.isdigit())
        if len(digits) >= 7:
            identifier = f"mobile:{digits[-10:]}"
    remote_addr = request.META.get("REMOTE_ADDR", "unknown")
    limited_ip = consume_rate_limit("login:ip:900", remote_addr, 30, 900)
    limited_identifier = consume_rate_limit("login:identity:900", identifier, 10, 900)
    return limited_ip or limited_identifier
