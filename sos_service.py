"""SayWell SOS - Emergency Alert, Escalation, Contact Management & Audit Logic."""

from __future__ import annotations

import os
import queue
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from notifications import send_sms_notification

# ---------------------------------------------------------------------------
# Thread-safe Real-Time Pub/Sub Broker (Server-Sent Events for Caregivers)
# ---------------------------------------------------------------------------

_sse_lock = threading.Lock()
_sse_subscribers: dict[int, list[queue.Queue]] = {}


def subscribe_caregiver(caregiver_id: int) -> queue.Queue:
    """Register an SSE queue for an authenticated caregiver."""
    q: queue.Queue = queue.Queue(maxsize=32)
    with _sse_lock:
        _sse_subscribers.setdefault(int(caregiver_id), []).append(q)
    return q


def unsubscribe_caregiver(caregiver_id: int, q: queue.Queue) -> None:
    with _sse_lock:
        lst = _sse_subscribers.get(int(caregiver_id), [])
        if q in lst:
            lst.remove(q)
        if not lst and int(caregiver_id) in _sse_subscribers:
            _sse_subscribers.pop(int(caregiver_id), None)


def count_connected_caregiver_streams(caregiver_ids: list[int]) -> int:
    with _sse_lock:
        return sum(1 for cid in caregiver_ids if _sse_subscribers.get(int(cid)))


def publish_sos_event(caregiver_ids: list[int], event_name: str, payload: dict[str, Any]) -> int:
    """Push a real-time SSE event to all active streams for authorised caregivers."""
    delivered = 0
    msg = {"event": event_name, "data": payload}
    with _sse_lock:
        for cid in caregiver_ids:
            for q in list(_sse_subscribers.get(int(cid), [])):
                try:
                    q.put_nowait(msg)
                    delivered += 1
                except queue.Full:
                    pass
    return delivered

EMERGENCY_TYPES: dict[str, dict[str, str]] = {
    "pain": {
        "label": "Pain or discomfort",
        "short": "Pain or discomfort",
        "icon": "pain",
    },
    "unwell": {
        "label": "Feeling unwell",
        "short": "Feeling unwell",
        "icon": "health",
    },
    "immediate_help": {
        "label": "Need immediate assistance",
        "short": "Immediate assistance",
        "icon": "emergency",
    },
    "medical_assistance": {
        "label": "Medical assistance needed",
        "short": "Medical assistance",
        "icon": "medical",
    },
    "other": {
        "label": "Other emergency",
        "short": "Other emergency",
        "icon": "alert",
    },
}

STATUS_DISPLAY_MAP = {
    "pending": "NEW",
    "delivered": "NEW",
    "acknowledged": "ACKNOWLEDGED",
    "resolved": "RESOLVED",
    "unresolved": "UNRESOLVED",
    "cancelled": "CANCELLED",
}

DEFAULT_ESCALATION_TIMEOUT = max(
    5, min(900, int(os.environ.get("SAYWELL_SOS_DEFAULT_TIMEOUT", "30")))
)
DUPLICATE_WINDOW_SECONDS = 30


def utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def utc_future_str(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


def parse_utc(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(ts, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Audit Logging
# ---------------------------------------------------------------------------

def log_audit(
    conn: sqlite3.Connection,
    alert_id: Optional[int],
    actor_id: Optional[int],
    actor_role: str,
    event_type: str,
    details: str = "",
) -> None:
    conn.execute(
        """
        INSERT INTO emergency_audit_log (alert_id, actor_id, actor_role, event_type, details, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (alert_id, actor_id, actor_role[:24], event_type[:64], details[:500], utc_now_str()),
    )


def get_alert_audit_log(conn: sqlite3.Connection, alert_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT l.*, u.full_name AS actor_name
        FROM emergency_audit_log l
        LEFT JOIN users u ON u.id = l.actor_id
        WHERE l.alert_id = ?
        ORDER BY l.audit_id ASC
        """,
        (alert_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_patient_audit_log(conn: sqlite3.Connection, patient_id: int, limit: int = 30) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT l.*, u.full_name AS actor_name
        FROM emergency_audit_log l
        LEFT JOIN emergency_alerts a ON a.alert_id = l.alert_id
        LEFT JOIN users u ON u.id = l.actor_id
        WHERE a.patient_id = ? OR (l.alert_id IS NULL AND l.actor_id = ?)
        ORDER BY l.audit_id DESC
        LIMIT ?
        """,
        (patient_id, patient_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Timeout & Emergency Contacts Management
# ---------------------------------------------------------------------------

def get_patient_sos_timeout(conn: sqlite3.Connection, patient_id: int) -> int:
    row = conn.execute(
        "SELECT sos_timeout_seconds FROM patient_profiles WHERE user_id = ?", (patient_id,)
    ).fetchone()
    if row and row["sos_timeout_seconds"]:
        return max(5, min(900, int(row["sos_timeout_seconds"])))
    return DEFAULT_ESCALATION_TIMEOUT


def update_patient_sos_timeout(conn: sqlite3.Connection, patient_id: int, seconds: int) -> int:
    clean = max(5, min(900, int(seconds)))
    conn.execute(
        "UPDATE patient_profiles SET sos_timeout_seconds = ? WHERE user_id = ?",
        (clean, patient_id),
    )
    conn.commit()
    return clean


def _is_approved_caregiver_link(conn: sqlite3.Connection, patient_id: int, caregiver_id: int) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM caregiver_connections
        WHERE patient_id = ? AND caregiver_id = ? AND status = 'approved'
        """,
        (patient_id, caregiver_id),
    ).fetchone()
    return bool(row)


def list_approved_caregivers_for_patient(conn: sqlite3.Connection, patient_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT u.id AS caregiver_id, u.full_name, u.email
        FROM caregiver_connections c
        JOIN users u ON u.id = c.caregiver_id
        WHERE c.patient_id = ? AND c.status = 'approved'
        ORDER BY u.full_name ASC
        """,
        (patient_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_emergency_contacts(conn: sqlite3.Connection, patient_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT ec.*,
               u.full_name AS linked_caregiver_name,
               u.email AS linked_caregiver_email,
               cc.status AS connection_status
        FROM emergency_contacts ec
        LEFT JOIN users u ON u.id = ec.caregiver_id
        LEFT JOIN caregiver_connections cc
               ON cc.patient_id = ec.patient_id AND cc.caregiver_id = ec.caregiver_id
        WHERE ec.patient_id = ?
        ORDER BY ec.priority_order ASC, ec.contact_id ASC
        """,
        (patient_id,),
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        if item["caregiver_id"]:
            item["is_verified_caregiver"] = item.get("connection_status") == "approved"
        else:
            item["is_verified_caregiver"] = False
        result.append(item)
    return result


def _normalize_role_tier(priority_order: int, requested_tier: str = "") -> str:
    if requested_tier in ("primary", "secondary", "other"):
        return requested_tier
    if priority_order == 1:
        return "primary"
    if priority_order == 2:
        return "secondary"
    return "other"


def add_emergency_contact(
    conn: sqlite3.Connection,
    patient_id: int,
    actor_id: int,
    actor_role: str,
    contact_name: str,
    relationship: str = "",
    phone: str = "",
    priority_order: int = 1,
    role_tier: str = "",
    caregiver_id: Optional[int] = None,
    is_authorized: bool = True,
    notify_sms: bool = False,
) -> dict[str, Any]:
    clean_name = (contact_name or "").strip()[:80]
    if len(clean_name) < 2:
        raise ValueError("Please enter the emergency contact's name.")

    clean_caregiver_id: Optional[int] = None
    if caregiver_id:
        cg_id = int(caregiver_id)
        if not _is_approved_caregiver_link(conn, patient_id, cg_id):
            raise ValueError(
                "Only caregivers with an approved connection to this patient can be linked as in-app emergency contacts."
            )
        clean_caregiver_id = cg_id

    try:
        prio = max(1, min(20, int(priority_order)))
    except (TypeError, ValueError):
        prio = 1
    tier = _normalize_role_tier(prio, role_tier)

    # Keep only one active primary by bumping previous primary down if needed
    if tier == "primary":
        prio = 1
        conn.execute(
            """
            UPDATE emergency_contacts
            SET role_tier = 'secondary', priority_order = CASE WHEN priority_order = 1 THEN 2 ELSE priority_order END
            WHERE patient_id = ? AND role_tier = 'primary'
            """,
            (patient_id,),
        )

    cur = conn.execute(
        """
        INSERT INTO emergency_contacts
            (patient_id, caregiver_id, contact_name, relationship, phone,
             priority_order, role_tier, is_authorized, notify_sms, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            patient_id,
            clean_caregiver_id,
            clean_name,
            (relationship or "").strip()[:48],
            (phone or "").strip()[:32],
            prio,
            tier,
            int(bool(is_authorized)),
            int(bool(notify_sms)),
            utc_now_str(),
            utc_now_str(),
        ),
    )
    log_audit(
        conn, None, actor_id, actor_role, "contact_added",
        f"Added emergency contact '{clean_name}' (priority {prio}, {tier}).",
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM emergency_contacts WHERE contact_id = ?", (cur.lastrowid,)
    ).fetchone()
    return dict(row)


def update_emergency_contact(
    conn: sqlite3.Connection,
    patient_id: int,
    actor_id: int,
    actor_role: str,
    contact_id: int,
    **updates: Any,
) -> dict[str, Any]:
    existing = conn.execute(
        "SELECT * FROM emergency_contacts WHERE contact_id = ? AND patient_id = ?",
        (contact_id, patient_id),
    ).fetchone()
    if not existing:
        raise ValueError("Emergency contact not found.")

    clean_name = str(updates.get("contact_name", existing["contact_name"])).strip()[:80]
    if len(clean_name) < 2:
        raise ValueError("Contact name must be at least 2 characters.")

    cg_raw = updates.get("caregiver_id", existing["caregiver_id"])
    clean_cg: Optional[int] = None
    if cg_raw not in (None, "", 0, "0"):
        cg_id = int(cg_raw)
        if not _is_approved_caregiver_link(conn, patient_id, cg_id):
            raise ValueError("Selected caregiver is not currently approved for this patient.")
        clean_cg = cg_id

    prio = max(1, min(20, int(updates.get("priority_order", existing["priority_order"]))))
    tier = _normalize_role_tier(prio, str(updates.get("role_tier", "")))
    if tier == "primary":
        prio = 1
        conn.execute(
            """
            UPDATE emergency_contacts
            SET role_tier = 'secondary', priority_order = CASE WHEN priority_order = 1 THEN 2 ELSE priority_order END
            WHERE patient_id = ? AND role_tier = 'primary' AND contact_id != ?
            """,
            (patient_id, contact_id),
        )

    is_authorized = int(bool(updates.get("is_authorized", existing["is_authorized"])))
    notify_sms = int(bool(updates.get("notify_sms", existing["notify_sms"])))

    conn.execute(
        """
        UPDATE emergency_contacts
        SET caregiver_id = ?, contact_name = ?, relationship = ?, phone = ?,
            priority_order = ?, role_tier = ?, is_authorized = ?, notify_sms = ?,
            updated_at = ?
        WHERE contact_id = ? AND patient_id = ?
        """,
        (
            clean_cg,
            clean_name,
            str(updates.get("relationship", existing["relationship"])).strip()[:48],
            str(updates.get("phone", existing["phone"])).strip()[:32],
            prio,
            tier,
            is_authorized,
            notify_sms,
            utc_now_str(),
            contact_id,
            patient_id,
        ),
    )
    log_audit(
        conn, None, actor_id, actor_role, "contact_updated",
        f"Updated emergency contact '{clean_name}' (priority {prio}, {tier}, authorized={bool(is_authorized)}).",
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM emergency_contacts WHERE contact_id = ?", (contact_id,)
    ).fetchone()
    return dict(row)


def delete_emergency_contact(
    conn: sqlite3.Connection, patient_id: int, actor_id: int, actor_role: str, contact_id: int
) -> None:
    existing = conn.execute(
        "SELECT contact_name FROM emergency_contacts WHERE contact_id = ? AND patient_id = ?",
        (contact_id, patient_id),
    ).fetchone()
    if not existing:
        raise ValueError("Emergency contact not found.")
    conn.execute(
        "DELETE FROM emergency_contacts WHERE contact_id = ? AND patient_id = ?",
        (contact_id, patient_id),
    )
    log_audit(
        conn, None, actor_id, actor_role, "contact_removed",
        f"Removed emergency contact '{existing['contact_name']}'.",
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Recipient Resolution & Dispatch
# ---------------------------------------------------------------------------

def _get_ordered_authorized_targets(conn: sqlite3.Connection, patient_id: int) -> list[dict[str, Any]]:
    """Build ordered priority list of authorised recipients for a patient.

    Rules:
    1. Configured emergency_contacts with is_authorized = 1.
       If linked to a caregiver_id, re-verify caregiver_connections.status == 'approved'!
    2. Fallback: any approved caregiver connected to the patient who is not yet
       in emergency_contacts, added after explicit priority contacts.
    """
    targets: list[dict[str, Any]] = []
    seen_caregiver_ids: set[int] = set()

    for c in list_emergency_contacts(conn, patient_id):
        if not c["is_authorized"]:
            continue
        if c["caregiver_id"]:
            if not _is_approved_caregiver_link(conn, patient_id, int(c["caregiver_id"])):
                continue
            seen_caregiver_ids.add(int(c["caregiver_id"]))
        targets.append({
            "contact_id": c["contact_id"],
            "caregiver_id": c["caregiver_id"],
            "recipient_name": c["contact_name"],
            "recipient_phone": c["phone"],
            "priority_order": int(c["priority_order"]),
            "role_tier": c["role_tier"],
            "notify_sms": bool(c["notify_sms"]),
        })

    # Include any other approved caregivers so alerts still reach someone authorised
    next_prio = (max((t["priority_order"] for t in targets), default=0)) + 1
    for cg in list_approved_caregivers_for_patient(conn, patient_id):
        cg_id = int(cg["caregiver_id"])
        if cg_id in seen_caregiver_ids:
            continue
        targets.append({
            "contact_id": None,
            "caregiver_id": cg_id,
            "recipient_name": cg["full_name"],
            "recipient_phone": "",
            "priority_order": next_prio,
            "role_tier": "primary" if next_prio == 1 else "secondary",
            "notify_sms": False,
        })
        next_prio += 1

    targets.sort(key=lambda t: (t["priority_order"], t["recipient_name"]))
    return targets


def _notify_target(
    conn: sqlite3.Connection,
    alert_row: dict[str, Any],
    patient_name: str,
    target: dict[str, Any],
    timeout_seconds: int,
    is_escalation: bool = False,
) -> dict[str, Any]:
    now = utc_now_str()
    due = utc_future_str(timeout_seconds)

    # Re-verify caregiver authorisation right before delivery
    if target["caregiver_id"] and not _is_approved_caregiver_link(
        conn, int(alert_row["patient_id"]), int(target["caregiver_id"])
    ):
        log_audit(
            conn, alert_row["alert_id"], None, "system", "recipient_skipped",
            f"Skipped unauthorized caregiver '{target['recipient_name']}'.",
        )
        cur = conn.execute(
            """
            INSERT INTO emergency_recipients
                (alert_id, contact_id, caregiver_id, recipient_name, recipient_phone,
                 priority_order, role_tier, channel, delivery_status, notified_at,
                 escalation_due_at, sms_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'in_app', 'skipped_unauthorized', ?, ?, 'skipped')
            """,
            (
                alert_row["alert_id"],
                target["contact_id"],
                target["caregiver_id"],
                target["recipient_name"],
                target["recipient_phone"],
                target["priority_order"],
                target["role_tier"],
                now,
                now,
            ),
        )
        return dict(conn.execute("SELECT * FROM emergency_recipients WHERE recipient_id = ?", (cur.lastrowid,)).fetchone())

    sms_status = "not_requested"
    if target["notify_sms"] and target["recipient_phone"]:
        sms_text = (
            f"SayWell SOS Alert for {patient_name}: {alert_row['emergency_label']} "
            f"{alert_row['message']} (Alert #{alert_row['alert_id']}). Please check SayWell."
        ).strip()
        sms_res = send_sms_notification(target["recipient_phone"], sms_text)
        sms_status = sms_res["status"]
        log_audit(
            conn, alert_row["alert_id"], None, "system", "sms_attempted",
            f"SMS to {target['recipient_name']}: {sms_res['status']} - {sms_res['detail']}",
        )

    channel = "in_app" if target["caregiver_id"] else ("sms_provider" if sms_status == "sent" else "sms_unconfigured")
    delivery_status = "queued"
    delivered_at = None
    if not target["caregiver_id"] and sms_status == "sent":
        delivery_status = "delivered"
        delivered_at = now

    cur = conn.execute(
        """
        INSERT INTO emergency_recipients
            (alert_id, contact_id, caregiver_id, recipient_name, recipient_phone,
             priority_order, role_tier, channel, delivery_status, notified_at,
             delivered_at, escalation_due_at, sms_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            alert_row["alert_id"],
            target["contact_id"],
            target["caregiver_id"],
            target["recipient_name"],
            target["recipient_phone"],
            target["priority_order"],
            target["role_tier"],
            channel,
            delivery_status,
            now,
            delivered_at,
            due,
            sms_status,
        ),
    )

    event = "escalated" if is_escalation else "recipient_notified"
    log_audit(
        conn, alert_row["alert_id"], None, "system", event,
        f"Notified {target['role_tier']} contact '{target['recipient_name']}' (priority {target['priority_order']}).",
    )
    return dict(conn.execute("SELECT * FROM emergency_recipients WHERE recipient_id = ?", (cur.lastrowid,)).fetchone())


# ---------------------------------------------------------------------------
# Creating, Escalating, Delivering & Acknowledging Alerts
# ---------------------------------------------------------------------------

def create_emergency_alert(
    conn: sqlite3.Connection,
    patient_id: int,
    emergency_type: str,
    message: str = "",
    client_request_id: Optional[str] = None,
) -> tuple[dict[str, Any], bool]:
    """Create a patient SOS alert with idempotency & duplicate protection.

    Returns (hydrated_alert_dict, is_duplicate).
    """
    etype = (emergency_type or "").strip().lower()
    if etype not in EMERGENCY_TYPES:
        raise ValueError("Please select a valid emergency type.")

    clean_msg = (message or "").strip()[:320]
    clean_req_id = (client_request_id or "").strip()[:80] or None

    # 1. Exact idempotency check (client_request_id retry)
    if clean_req_id:
        existing = conn.execute(
            "SELECT alert_id FROM emergency_alerts WHERE client_request_id = ? AND patient_id = ?",
            (clean_req_id, patient_id),
        ).fetchone()
        if existing:
            log_audit(
                conn, existing["alert_id"], patient_id, "patient", "duplicate_blocked",
                f"Duplicate SOS retry ignored (client_request_id={clean_req_id}).",
            )
            conn.commit()
            return get_alert_detail(conn, int(existing["alert_id"])), True  # type: ignore[return-value]

    # 2. Rapid duplicate active alert check (same patient + same emergency_type within window)
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=DUPLICATE_WINDOW_SECONDS)).strftime("%Y-%m-%d %H:%M:%S")
    recent = conn.execute(
        """
        SELECT alert_id FROM emergency_alerts
        WHERE patient_id = ?
          AND emergency_type = ?
          AND status IN ('pending', 'delivered')
          AND created_at >= ?
        ORDER BY alert_id DESC
        LIMIT 1
        """,
        (patient_id, etype, cutoff),
    ).fetchone()
    if recent:
        log_audit(
            conn, recent["alert_id"], patient_id, "patient", "duplicate_blocked",
            f"Rapid duplicate '{etype}' alert within {DUPLICATE_WINDOW_SECONDS}s merged to existing alert.",
        )
        conn.commit()
        return get_alert_detail(conn, int(recent["alert_id"])), True  # type: ignore[return-value]

    timeout_seconds = get_patient_sos_timeout(conn, patient_id)
    label = EMERGENCY_TYPES[etype]["label"]
    now = utc_now_str()

    cur = conn.execute(
        """
        INSERT INTO emergency_alerts
            (patient_id, emergency_type, emergency_label, message, client_request_id,
             escalation_timeout_seconds, current_priority_notified, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, 'pending', ?)
        """,
        (patient_id, etype, label, clean_msg, clean_req_id, timeout_seconds, now),
    )
    alert_id = int(cur.lastrowid)
    log_audit(
        conn, alert_id, patient_id, "patient", "alert_created",
        f"SOS alert created: {label}" + (f" | Message: {clean_msg}" if clean_msg else ""),
    )

    patient_row = conn.execute("SELECT full_name FROM users WHERE id = ?", (patient_id,)).fetchone()
    patient_name = patient_row["full_name"] if patient_row else "Patient"
    targets = _get_ordered_authorized_targets(conn, patient_id)

    alert_dict = dict(conn.execute("SELECT * FROM emergency_alerts WHERE alert_id = ?", (alert_id,)).fetchone())

    if targets:
        # Immediately notify ALL authorised, approved in-app caregivers simultaneously
        # (so every connected caregiver gets the alert and repeating alarm immediately),
        # while keeping unnotified external contacts queued for timeout escalation.
        in_app_targets = [t for t in targets if t["caregiver_id"]]
        if in_app_targets:
            initial_batch = in_app_targets
            highest_prio = max(t["priority_order"] for t in initial_batch)
        else:
            first_prio = targets[0]["priority_order"]
            initial_batch = [t for t in targets if t["priority_order"] == first_prio]
            highest_prio = first_prio

        for t in initial_batch:
            _notify_target(conn, alert_dict, patient_name, t, timeout_seconds, is_escalation=False)
        conn.execute(
            "UPDATE emergency_alerts SET current_priority_notified = ? WHERE alert_id = ?",
            (highest_prio, alert_id),
        )
    else:
        conn.execute(
            "UPDATE emergency_alerts SET status = 'unresolved' WHERE alert_id = ?",
            (alert_id,),
        )
        log_audit(
            conn, alert_id, None, "system", "marked_unresolved",
            "No authorised emergency contacts or approved caregivers are configured for this patient.",
        )

    conn.commit()
    detail = get_alert_detail(conn, alert_id)  # type: ignore[return-value]
    cg_ids = [int(r["caregiver_id"]) for r in detail["recipients"] if r.get("caregiver_id")]
    if cg_ids:
        publish_sos_event(cg_ids, "sos_beep", {
            "alert_id": detail["alert_id"],
            "patient_id": detail["patient_id"],
            "patient_name": detail["patient_name"],
            "emergency_type": detail["emergency_type"],
            "emergency_label": detail["emergency_label"],
            "message": detail["message"],
            "created_at": detail["created_at"],
            "display_status": detail["display_status"],
            "beep": True,
        })
    return detail, False


def process_escalations(conn: sqlite3.Connection) -> int:
    """Check active unacknowledged alerts and escalate past their timeout.

    Returns the number of escalation/unresolved transitions performed.
    """
    now_str = utc_now_str()
    active_alerts = conn.execute(
        """
        SELECT a.*, u.full_name AS patient_name
        FROM emergency_alerts a
        JOIN users u ON u.id = a.patient_id
        WHERE a.status IN ('pending', 'delivered')
          AND a.acknowledged_at IS NULL
        ORDER BY a.alert_id ASC
        """
    ).fetchall()

    changes = 0
    for row in active_alerts:
        alert = dict(row)
        alert_id = int(alert["alert_id"])
        patient_id = int(alert["patient_id"])
        current_prio = int(alert["current_priority_notified"] or 0)
        timeout_seconds = int(alert["escalation_timeout_seconds"] or DEFAULT_ESCALATION_TIMEOUT)

        # Find latest due time for the current priority tier
        tier_row = conn.execute(
            """
            SELECT MAX(escalation_due_at) AS due_at
            FROM emergency_recipients
            WHERE alert_id = ? AND priority_order = ?
            """,
            (alert_id, current_prio),
        ).fetchone()
        due_at = tier_row["due_at"] if tier_row else None
        if not due_at or due_at > now_str:
            continue

        # Time has expired for current tier — look for next authorised contact
        already_notified = {
            (r["contact_id"], r["caregiver_id"])
            for r in conn.execute(
                "SELECT contact_id, caregiver_id FROM emergency_recipients WHERE alert_id = ?",
                (alert_id,),
            ).fetchall()
        }
        all_targets = _get_ordered_authorized_targets(conn, patient_id)
        remaining = [
            t for t in all_targets
            if (t["contact_id"], t["caregiver_id"]) not in already_notified
        ]

        if remaining:
            next_prio = min(t["priority_order"] for t in remaining)
            next_batch = [t for t in remaining if t["priority_order"] == next_prio]
            for t in next_batch:
                _notify_target(conn, alert, alert["patient_name"], t, timeout_seconds, is_escalation=True)
            conn.execute(
                "UPDATE emergency_alerts SET current_priority_notified = ? WHERE alert_id = ?",
                (max(current_prio, next_prio), alert_id),
            )
            changes += 1
        else:
            conn.execute(
                "UPDATE emergency_alerts SET status = 'unresolved' WHERE alert_id = ?",
                (alert_id,),
            )
            log_audit(
                conn, alert_id, None, "system", "marked_unresolved",
                "All authorised emergency contacts timed out without acknowledgement.",
            )
            changes += 1

    if changes:
        conn.commit()
    return changes


def get_alert_detail(conn: sqlite3.Connection, alert_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT a.*,
               p.full_name AS patient_name,
               pf.emergency_contact_phone,
               ack.full_name AS acknowledged_by_name
        FROM emergency_alerts a
        JOIN users p ON p.id = a.patient_id
        LEFT JOIN patient_profiles pf ON pf.user_id = a.patient_id
        LEFT JOIN users ack ON ack.id = a.acknowledged_by
        WHERE a.alert_id = ?
        """,
        (alert_id,),
    ).fetchone()
    if not row:
        return None
    alert = dict(row)
    recipients = [
        dict(r) for r in conn.execute(
            """
            SELECT * FROM emergency_recipients
            WHERE alert_id = ?
            ORDER BY priority_order ASC, recipient_id ASC
            """,
            (alert_id,),
        ).fetchall()
    ]
    alert["recipients"] = recipients
    alert["audit_log"] = get_alert_audit_log(conn, alert_id)
    alert["emergency_services_contacted"] = False
    alert["display_status"] = STATUS_DISPLAY_MAP.get(alert["status"], str(alert["status"]).upper())
    alert["is_alarm_active"] = (
        alert["status"] in ("pending", "delivered", "unresolved") and not alert["acknowledged_at"]
    )

    # Compute remaining seconds until next escalation (for UI countdown)
    alert["next_escalation_in_seconds"] = None
    if alert["status"] in ("pending", "delivered") and not alert["acknowledged_at"]:
        due_candidates = [
            r["escalation_due_at"] for r in recipients
            if r["priority_order"] == alert["current_priority_notified"] and r["escalation_due_at"]
        ]
        if due_candidates:
            due_dt = parse_utc(max(due_candidates))
            if due_dt:
                rem = int((due_dt - datetime.now(timezone.utc)).total_seconds())
                alert["next_escalation_in_seconds"] = max(0, rem)
    return alert


def list_patient_alerts(conn: sqlite3.Connection, patient_id: int, limit: int = 20) -> list[dict[str, Any]]:
    process_escalations(conn)
    ids = [
        int(r["alert_id"])
        for r in conn.execute(
            "SELECT alert_id FROM emergency_alerts WHERE patient_id = ? ORDER BY alert_id DESC LIMIT ?",
            (patient_id, limit),
        ).fetchall()
    ]
    return [a for a in (get_alert_detail(conn, aid) for aid in ids) if a]


def list_caregiver_alerts(
    conn: sqlite3.Connection, caregiver_id: int, mark_delivered: bool = True, limit: int = 25
) -> list[dict[str, Any]]:
    """Return ONLY alerts where this caregiver is an authorised recipient."""
    process_escalations(conn)
    rows = conn.execute(
        """
        SELECT DISTINCT r.alert_id, r.recipient_id, r.delivery_status
        FROM emergency_recipients r
        JOIN emergency_alerts a ON a.alert_id = r.alert_id
        JOIN caregiver_connections cc
          ON cc.patient_id = a.patient_id AND cc.caregiver_id = r.caregiver_id
        WHERE r.caregiver_id = ?
          AND cc.status = 'approved'
        ORDER BY r.alert_id DESC
        LIMIT ?
        """,
        (caregiver_id, limit),
    ).fetchall()

    now = utc_now_str()
    updated = False
    if mark_delivered:
        for r in rows:
            if r["delivery_status"] == "queued":
                conn.execute(
                    """
                    UPDATE emergency_recipients
                    SET delivery_status = 'delivered', delivered_at = ?
                    WHERE recipient_id = ? AND delivery_status = 'queued'
                    """,
                    (now, r["recipient_id"]),
                )
                # Move alert pending -> delivered (NEVER acknowledged/resolved!)
                conn.execute(
                    """
                    UPDATE emergency_alerts
                    SET status = 'delivered'
                    WHERE alert_id = ? AND status = 'pending'
                    """,
                    (r["alert_id"],),
                )
                log_audit(
                    conn, r["alert_id"], caregiver_id, "caregiver", "recipient_delivered",
                    "Alert delivered to active caregiver dashboard (not yet acknowledged).",
                )
                updated = True
    if updated:
        conn.commit()

    alerts = []
    for r in rows:
        detail = get_alert_detail(conn, int(r["alert_id"]))
        if detail:
            alerts.append(detail)
    return alerts


def can_caregiver_access_alert(conn: sqlite3.Connection, caregiver_id: int, alert_id: int) -> bool:
    row = conn.execute(
        """
        SELECT 1
        FROM emergency_recipients r
        JOIN emergency_alerts a ON a.alert_id = r.alert_id
        JOIN caregiver_connections cc
          ON cc.patient_id = a.patient_id AND cc.caregiver_id = r.caregiver_id
        WHERE r.alert_id = ?
          AND r.caregiver_id = ?
          AND cc.status = 'approved'
        """,
        (alert_id, caregiver_id),
    ).fetchone()
    return bool(row)


def acknowledge_alert(
    conn: sqlite3.Connection, alert_id: int, caregiver_id: int
) -> tuple[dict[str, Any], bool]:
    """Acknowledge an alert safely with duplicate-acknowledgement protection.

    Returns (hydrated_alert_dict, already_acknowledged).
    """
    if not can_caregiver_access_alert(conn, caregiver_id, alert_id):
        log_audit(
            conn, alert_id, caregiver_id, "caregiver", "unauthorized_access_blocked",
            "Blocked unauthorized caregiver attempt to acknowledge alert.",
        )
        conn.commit()
        raise PermissionError("You are not authorised to acknowledge this alert.")

    alert = conn.execute(
        "SELECT * FROM emergency_alerts WHERE alert_id = ?", (alert_id,)
    ).fetchone()
    if not alert:
        raise ValueError("Alert not found.")
    if alert["status"] == "cancelled":
        raise ValueError("This alert was already cancelled by the patient.")

    # Duplicate acknowledgement protection: keep original acknowledger/timestamp
    if alert["acknowledged_at"]:
        log_audit(
            conn, alert_id, caregiver_id, "caregiver", "duplicate_ack_ignored",
            "Duplicate acknowledgement ignored; alert was already acknowledged.",
        )
        conn.commit()
        return get_alert_detail(conn, alert_id), True  # type: ignore[return-value]

    now = utc_now_str()
    conn.execute(
        """
        UPDATE emergency_recipients
        SET acknowledged_at = COALESCE(acknowledged_at, ?),
            acknowledged_by = COALESCE(acknowledged_by, ?),
            delivery_status = 'delivered',
            delivered_at = COALESCE(delivered_at, ?)
        WHERE alert_id = ? AND caregiver_id = ?
        """,
        (now, caregiver_id, now, alert_id, caregiver_id),
    )
    conn.execute(
        """
        UPDATE emergency_alerts
        SET status = 'acknowledged',
            acknowledged_by = ?,
            acknowledged_at = ?
        WHERE alert_id = ?
        """,
        (caregiver_id, now, alert_id),
    )
    cg = conn.execute("SELECT full_name FROM users WHERE id = ?", (caregiver_id,)).fetchone()
    cg_name = cg["full_name"] if cg else f"Caregiver #{caregiver_id}"
    log_audit(
        conn, alert_id, caregiver_id, "caregiver", "acknowledged",
        f"Alert acknowledged by {cg_name}. All connected caregivers notified to stop alarm.",
    )
    conn.commit()
    detail = get_alert_detail(conn, alert_id)  # type: ignore[return-value]
    cg_ids = [int(r["caregiver_id"]) for r in detail["recipients"] if r.get("caregiver_id")]
    if cg_ids:
        publish_sos_event(cg_ids, "sos_acknowledged", {
            "alert_id": detail["alert_id"],
            "acknowledged_by_name": detail.get("acknowledged_by_name"),
            "acknowledged_at": detail.get("acknowledged_at"),
            "display_status": detail["display_status"],
        })
    return detail, False


def resolve_alert(
    conn: sqlite3.Connection, alert_id: int, actor_id: int, actor_role: str
) -> dict[str, Any]:
    """Explicitly mark an acknowledged alert as RESOLVED (never happens on delivery)."""
    alert = conn.execute(
        "SELECT * FROM emergency_alerts WHERE alert_id = ?", (alert_id,)
    ).fetchone()
    if not alert:
        raise ValueError("Alert not found.")

    if actor_role == "patient":
        if int(alert["patient_id"]) != int(actor_id):
            raise PermissionError("You can only resolve your own alerts.")
    elif actor_role == "caregiver":
        if not can_caregiver_access_alert(conn, actor_id, alert_id):
            raise PermissionError("You are not authorised to resolve this alert.")
    else:
        raise PermissionError("Invalid role.")

    if alert["status"] == "cancelled":
        raise ValueError("Cancelled alerts cannot be marked resolved.")
    if not alert["acknowledged_at"]:
        raise ValueError("Please acknowledge the emergency before marking it resolved.")

    if alert["status"] != "resolved":
        now = utc_now_str()
        conn.execute(
            "UPDATE emergency_alerts SET status = 'resolved', resolved_at = ? WHERE alert_id = ?",
            (now, alert_id),
        )
        log_audit(
            conn, alert_id, actor_id, actor_role, "resolved",
            "Emergency alert explicitly marked RESOLVED.",
        )
        conn.commit()
    return get_alert_detail(conn, alert_id)  # type: ignore[return-value]


def cancel_patient_alert(conn: sqlite3.Connection, alert_id: int, patient_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM emergency_alerts WHERE alert_id = ? AND patient_id = ?",
        (alert_id, patient_id),
    ).fetchone()
    if not row:
        raise ValueError("Alert not found.")
    if row["status"] == "acknowledged":
        raise ValueError("This alert has already been acknowledged by a caregiver.")
    conn.execute(
        "UPDATE emergency_alerts SET status = 'cancelled', resolved_at = ? WHERE alert_id = ?",
        (utc_now_str(), alert_id),
    )
    log_audit(conn, alert_id, patient_id, "patient", "alert_cancelled", "Patient cancelled the alert.")
    conn.commit()
    return get_alert_detail(conn, alert_id)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Web Push Subscriptions
# ---------------------------------------------------------------------------

def save_push_subscription(
    conn: sqlite3.Connection, user_id: int, endpoint: str, p256dh: str = "", auth: str = ""
) -> None:
    clean_ep = (endpoint or "").strip()
    if not clean_ep:
        raise ValueError("Missing push endpoint.")
    existing = conn.execute(
        "SELECT sub_id FROM push_subscriptions WHERE endpoint = ?", (clean_ep,)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE push_subscriptions SET user_id = ?, p256dh = ?, auth = ? WHERE sub_id = ?",
            (user_id, p256dh[:300], auth[:160], existing["sub_id"]),
        )
    else:
        conn.execute(
            """
            INSERT INTO push_subscriptions (user_id, endpoint, p256dh, auth, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, clean_ep, p256dh[:300], auth[:160], utc_now_str()),
        )
    conn.commit()


# ---------------------------------------------------------------------------
# Background Escalation Ticker (Optional daemon thread for live server)
# ---------------------------------------------------------------------------

_scheduler_started = False
_scheduler_lock = threading.Lock()


def start_escalation_scheduler(get_conn_fn, interval_seconds: int = 5) -> None:
    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return
        _scheduler_started = True

    def _loop() -> None:
        while True:
            time.sleep(interval_seconds)
            try:
                conn = get_conn_fn()
                try:
                    process_escalations(conn)
                finally:
                    conn.close()
            except Exception:
                pass

    t = threading.Thread(target=_loop, name="saywell-sos-escalator", daemon=True)
    t.start()
