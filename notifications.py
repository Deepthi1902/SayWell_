"""Configurable notification helpers for SayWell SOS.

No API keys or credentials are hardcoded. Configure optional SMS / Web Push
providers strictly through environment variables:

  SAYWELL_SMS_PROVIDER        = none | twilio | webhook
  TWILIO_ACCOUNT_SID          = ...
  TWILIO_AUTH_TOKEN           = ...
  TWILIO_FROM_NUMBER          = ...
  SAYWELL_SMS_WEBHOOK_URL     = https://...
  SAYWELL_SMS_WEBHOOK_TOKEN   = ...
  SAYWELL_VAPID_PUBLIC_KEY    = ...
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def get_sms_provider_name() -> str:
    provider = (os.environ.get("SAYWELL_SMS_PROVIDER") or "none").strip().lower()
    if provider not in ("none", "twilio", "webhook"):
        return "none"
    return provider


def get_notification_config_summary() -> dict[str, Any]:
    provider = get_sms_provider_name()
    sms_ready = False
    if provider == "twilio":
        sms_ready = all(
            bool(os.environ.get(k))
            for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER")
        )
    elif provider == "webhook":
        sms_ready = bool(os.environ.get("SAYWELL_SMS_WEBHOOK_URL"))

    vapid_public = os.environ.get("SAYWELL_VAPID_PUBLIC_KEY", "").strip()
    return {
        "sms_provider": provider,
        "sms_configured": sms_ready,
        "web_push_vapid_configured": bool(vapid_public),
        "vapid_public_key": vapid_public,
        "emergency_services_auto_contacted": False,
    }


def send_sms_notification(to_phone: str, message_body: str) -> dict[str, Any]:
    """Attempt optional SMS dispatch via a configured provider.

    Never claims SMS delivery when unconfigured or when the HTTP call fails.
    """
    clean_phone = (to_phone or "").strip()
    if not clean_phone:
        return {"status": "skipped_no_phone", "detail": "No phone number configured for contact."}

    provider = get_sms_provider_name()
    if provider == "none":
        return {
            "status": "provider_not_configured",
            "detail": "SMS provider not configured (set SAYWELL_SMS_PROVIDER and credentials in environment).",
        }

    if provider == "twilio":
        sid = os.environ.get("TWILIO_ACCOUNT_SID", "").strip()
        token = os.environ.get("TWILIO_AUTH_TOKEN", "").strip()
        from_num = os.environ.get("TWILIO_FROM_NUMBER", "").strip()
        if not (sid and token and from_num):
            return {
                "status": "provider_not_configured",
                "detail": "Twilio environment variables are incomplete.",
            }
        url = f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(sid)}/Messages.json"
        data = urllib.parse.urlencode(
            {"To": clean_phone, "From": from_num, "Body": message_body[:480]}
        ).encode("utf-8")
        auth = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Basic {auth}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                if 200 <= resp.status < 300:
                    return {"status": "sent", "detail": f"Accepted by Twilio (HTTP {resp.status})."}
                return {"status": "failed", "detail": f"Twilio returned HTTP {resp.status}."}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return {"status": "failed", "detail": f"Twilio dispatch failed: {exc}"}

    if provider == "webhook":
        webhook_url = os.environ.get("SAYWELL_SMS_WEBHOOK_URL", "").strip()
        if not webhook_url:
            return {
                "status": "provider_not_configured",
                "detail": "SAYWELL_SMS_WEBHOOK_URL is not configured.",
            }
        headers = {"Content-Type": "application/json"}
        webhook_token = os.environ.get("SAYWELL_SMS_WEBHOOK_TOKEN", "").strip()
        if webhook_token:
            headers["Authorization"] = f"Bearer {webhook_token}"
        payload = json.dumps({"to": clean_phone, "message": message_body[:480]}).encode("utf-8")
        req = urllib.request.Request(webhook_url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                if 200 <= resp.status < 300:
                    return {"status": "sent", "detail": f"Accepted by SMS webhook (HTTP {resp.status})."}
                return {"status": "failed", "detail": f"SMS webhook returned HTTP {resp.status}."}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return {"status": "failed", "detail": f"SMS webhook dispatch failed: {exc}"}

    return {"status": "provider_not_configured", "detail": "Unknown SMS provider."}
