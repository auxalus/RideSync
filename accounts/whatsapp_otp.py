"""HTTP client bridge for the local Baileys WhatsApp QR OTP gateway."""

import json
import urllib.error
import urllib.request

from django.conf import settings


def _gateway_request(path, payload=None, timeout=3.0):
    base_url = getattr(settings, "BAILEYS_GATEWAY_URL", "http://127.0.0.1:3100").rstrip("/")
    token = getattr(settings, "BAILEYS_GATEWAY_TOKEN", "").strip()
    if not token:
        raise urllib.error.URLError("BAILEYS_GATEWAY_TOKEN is not configured.")

    url = f"{base_url}{path}"
    data = None
    headers = {"Authorization": f"Bearer {token}"}
    method = "GET"
    if payload is not None:
        method = "POST"
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8") or "{}"
        return resp.status, json.loads(raw)


def get_gateway_status():
    """Return current Baileys QR/session status without raising on network errors."""
    if not getattr(settings, "BAILEYS_GATEWAY_ENABLED", True):
        return {
            "reachable": False,
            "status": "disabled",
            "qr_data_url": None,
            "connected_phone": None,
            "connected_name": None,
            "last_error": "Baileys gateway is disabled in settings.",
        }
    if not getattr(settings, "BAILEYS_GATEWAY_TOKEN", "").strip():
        return {
            "reachable": False,
            "status": "disabled",
            "qr_data_url": None,
            "connected_phone": None,
            "connected_name": None,
            "last_error": "BAILEYS_GATEWAY_TOKEN is not configured.",
        }

    try:
        _, body = _gateway_request("/status", timeout=1.5)
        return {
            "reachable": True,
            "status": body.get("status", "connecting"),
            "qr_data_url": body.get("qrDataUrl"),
            "connected_phone": body.get("connectedPhone"),
            "connected_name": body.get("connectedName"),
            "last_error": body.get("lastError"),
        }
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return {
            "reachable": False,
            "status": "offline",
            "qr_data_url": None,
            "connected_phone": None,
            "connected_name": None,
            "last_error": "Baileys gateway service is not running (port 3100).",
        }


def trigger_gateway_action(action):
    """Trigger reconnect or logout on the Baileys WhatsApp gateway."""
    if action not in ("reconnect", "logout"):
        return False, "Unsupported gateway action."
    if not getattr(settings, "BAILEYS_GATEWAY_TOKEN", "").strip():
        return False, "BAILEYS_GATEWAY_TOKEN is not configured."
    try:
        _, body = _gateway_request(f"/{action}", payload={}, timeout=3.0)
        return bool(body.get("ok")), body.get("message", "Done")
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8") or "{}")
            return False, body.get("error") or str(exc)
        except ValueError:
            return False, str(exc)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False, "Baileys gateway is offline. Start it with: npm --prefix whatsapp_gateway start"


def send_whatsapp_otp(phone, otp_code, purpose="login"):
    """Attempt to deliver a 6-digit OTP via the linked Baileys WhatsApp session.

    Returns (delivered: bool, code: str, error_message: str | None).
    """
    if not getattr(settings, "BAILEYS_GATEWAY_ENABLED", True):
        return False, "disabled", "Baileys gateway disabled."
    if not getattr(settings, "BAILEYS_GATEWAY_TOKEN", "").strip():
        return False, "not_configured", "BAILEYS_GATEWAY_TOKEN is not configured."

    try:
        _, body = _gateway_request(
            "/send-otp",
            payload={"phone": phone, "otp": otp_code, "purpose": purpose},
            timeout=5.0,
        )
        if body.get("ok"):
            return True, "whatsapp", None
        return False, body.get("code", "send_failed"), body.get("error", "WhatsApp send failed.")
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8") or "{}")
            return False, body.get("code", "http_error"), body.get("error") or str(exc)
        except ValueError:
            return False, "http_error", str(exc)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False, "offline", "Baileys WhatsApp gateway is offline."
