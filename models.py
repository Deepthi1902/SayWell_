"""Data access and permission helpers for SayWell."""

from __future__ import annotations

import re
import sqlite3
from typing import Any, Optional

from werkzeug.security import check_password_hash, generate_password_hash

from database import generate_invitation_code


VALID_BUTTON_SIZES = {"small", "medium", "large"}
VALID_TEXT_SIZES = {"small", "medium", "large", "xlarge"}
VALID_THEMES = {"light", "dark"}
VALID_MODES = {"simple", "standard"}
VALID_LANGS = {"te-IN", "hi-IN", "en-IN", "en-US", "en-GB", "ta-IN", "ml-IN", "es-ES", "fr-FR"}

ALLOWED_SYMBOL_ICONS = [
    "food", "meal", "snack", "fruit", "tea", "water",
    "happy", "sad", "worried", "calm", "heart", "sleep",
    "health", "medicine", "dizzy", "cold", "warm", "lungs",
    "pain", "headache", "stomach", "alert", "help", "hand",
    "clock", "repeat", "move", "glasses", "family", "phone",
    "bathroom", "activity", "moon", "music", "yes", "no",
    "question", "check", "stop", "emergency", "medical", "chat",
]


def slugify(text: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return value[:48] or "custom"


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def is_valid_email(email: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email or ""))


# ---------------------------------------------------------------------------
# Users & Authentication
# ---------------------------------------------------------------------------

def create_user(
    conn: sqlite3.Connection,
    full_name: str,
    email: str,
    password: str,
    role: str,
    preferred_language: str = "en-US",
) -> dict[str, Any]:
    clean_name = full_name.strip()
    clean_email = normalize_email(email)
    if role not in ("patient", "caregiver"):
        raise ValueError("Invalid account role.")
    if len(clean_name) < 2:
        raise ValueError("Please enter your full name (at least 2 characters).")
    if not is_valid_email(clean_email):
        raise ValueError("Please enter a valid email address.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters long.")

    existing = conn.execute(
        "SELECT id FROM users WHERE email = ?", (clean_email,)
    ).fetchone()
    if existing:
        raise ValueError("An account with this email already exists.")

    pw_hash = generate_password_hash(password)
    cur = conn.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role, is_demo)
        VALUES (?, ?, ?, ?, 0)
        """,
        (clean_name, clean_email, pw_hash, role),
    )
    user_id = int(cur.lastrowid)

    lang = preferred_language if preferred_language in VALID_LANGS else "en-US"
    conn.execute(
        """
        INSERT INTO accessibility_settings
            (user_id, button_size, text_size, theme, speech_rate, speech_lang, speech_voice, interaction_mode)
        VALUES (?, 'large', 'medium', 'light', 0.9, ?, '', 'standard')
        """,
        (user_id, lang),
    )

    if role == "patient":
        code = generate_invitation_code(conn)
        conn.execute(
            """
            INSERT INTO patient_profiles (user_id, invitation_code, preferred_language)
            VALUES (?, ?, ?)
            """,
            (user_id, code, lang),
        )

    conn.commit()
    return get_user_by_id(conn, user_id)  # type: ignore[return-value]


def authenticate_user(
    conn: sqlite3.Connection, email: str, password: str, expected_role: Optional[str] = None
) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM users WHERE email = ?", (normalize_email(email),)
    ).fetchone()
    if not row:
        return None
    if expected_role and row["role"] != expected_role:
        return None
    if not check_password_hash(row["password_hash"], password or ""):
        return None
    return dict(row)


def get_user_by_id(conn: sqlite3.Connection, user_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT id, full_name, email, role, is_demo, created_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


def get_patient_profile(conn: sqlite3.Connection, patient_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT p.*, u.full_name, u.email, u.is_demo
        FROM patient_profiles p
        JOIN users u ON u.id = p.user_id
        WHERE p.user_id = ?
        """,
        (patient_id,),
    ).fetchone()
    return dict(row) if row else None


def update_patient_profile(
    conn: sqlite3.Connection,
    patient_id: int,
    emergency_contact_name: str,
    emergency_contact_phone: str,
    communication_notes: str,
) -> None:
    conn.execute(
        """
        UPDATE patient_profiles
        SET emergency_contact_name = ?,
            emergency_contact_phone = ?,
            communication_notes = ?
        WHERE user_id = ?
        """,
        (
            emergency_contact_name.strip()[:80],
            emergency_contact_phone.strip()[:40],
            communication_notes.strip()[:400],
            patient_id,
        ),
    )
    conn.commit()


def regenerate_invitation_code(conn: sqlite3.Connection, patient_id: int) -> str:
    new_code = generate_invitation_code(conn)
    conn.execute(
        "UPDATE patient_profiles SET invitation_code = ? WHERE user_id = ?",
        (new_code, patient_id),
    )
    conn.commit()
    return new_code


# ---------------------------------------------------------------------------
# Accessibility Settings
# ---------------------------------------------------------------------------

def get_accessibility_settings(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM accessibility_settings WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row:
        return dict(row)
    return {
        "user_id": user_id,
        "button_size": "large",
        "text_size": "medium",
        "theme": "light",
        "speech_rate": 0.9,
        "speech_lang": "en-US",
        "speech_voice": "",
        "interaction_mode": "standard",
    }


def update_accessibility_settings(
    conn: sqlite3.Connection, user_id: int, data: dict[str, Any]
) -> dict[str, Any]:
    current = get_accessibility_settings(conn, user_id)
    button_size = data.get("button_size", current["button_size"])
    if button_size not in VALID_BUTTON_SIZES:
        button_size = current["button_size"]

    text_size = data.get("text_size", current["text_size"])
    if text_size not in VALID_TEXT_SIZES:
        text_size = current["text_size"]

    theme = data.get("theme", current["theme"])
    if theme not in VALID_THEMES:
        theme = current["theme"]

    try:
        speech_rate = float(data.get("speech_rate", current["speech_rate"]))
    except (TypeError, ValueError):
        speech_rate = float(current["speech_rate"])
    speech_rate = round(max(0.5, min(1.6, speech_rate)), 2)

    speech_lang = str(data.get("speech_lang", current["speech_lang"]) or "en-US").strip()
    if speech_lang not in VALID_LANGS:
        speech_lang = "en-US"

    speech_voice = str(data.get("speech_voice", current["speech_voice"]) or "").strip()[:120]

    interaction_mode = data.get("interaction_mode", current["interaction_mode"])
    if interaction_mode not in VALID_MODES:
        interaction_mode = current["interaction_mode"]

    exists = conn.execute(
        "SELECT 1 FROM accessibility_settings WHERE user_id = ?", (user_id,)
    ).fetchone()
    if exists:
        conn.execute(
            """
            UPDATE accessibility_settings
            SET button_size = ?, text_size = ?, theme = ?, speech_rate = ?,
                speech_lang = ?, speech_voice = ?, interaction_mode = ?,
                updated_at = datetime('now')
            WHERE user_id = ?
            """,
            (button_size, text_size, theme, speech_rate, speech_lang, speech_voice, interaction_mode, user_id),
        )
    else:
        conn.execute(
            """
            INSERT INTO accessibility_settings
                (user_id, button_size, text_size, theme, speech_rate, speech_lang, speech_voice, interaction_mode)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, button_size, text_size, theme, speech_rate, speech_lang, speech_voice, interaction_mode),
        )
    conn.execute(
        "UPDATE patient_profiles SET preferred_language = ? WHERE user_id = ?",
        (speech_lang, user_id),
    )
    conn.commit()
    return get_accessibility_settings(conn, user_id)


# ---------------------------------------------------------------------------
# Patient-Caregiver Connections & RBAC
# ---------------------------------------------------------------------------

def get_connection_record(
    conn: sqlite3.Connection, patient_id: int, caregiver_id: int
) -> Optional[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT * FROM caregiver_connections
        WHERE patient_id = ? AND caregiver_id = ?
        """,
        (patient_id, caregiver_id),
    ).fetchone()
    return dict(row) if row else None


def is_approved_caregiver(
    conn: sqlite3.Connection, caregiver_id: int, patient_id: int, permission: Optional[str] = None
) -> bool:
    """Backend RBAC check: caregiver must be approved and hold the requested permission."""
    row = get_connection_record(conn, patient_id, caregiver_id)
    if not row or row["status"] != "approved":
        return False
    if permission is None:
        return True
    if permission not in ("can_manage_vocab", "can_manage_settings", "can_view_shared_messages"):
        return False
    return bool(row[permission])


def request_connection_by_code(
    conn: sqlite3.Connection, caregiver_id: int, invitation_code: str, request_note: str = ""
) -> dict[str, Any]:
    code = (invitation_code or "").strip().upper()
    if not code:
        raise ValueError("Please enter a patient invitation code.")

    profile = conn.execute(
        "SELECT user_id, invitation_code FROM patient_profiles WHERE UPPER(invitation_code) = ?",
        (code,),
    ).fetchone()
    if not profile:
        raise ValueError("No matching invitation code found. Please double-check with the patient.")

    patient_id = int(profile["user_id"])
    existing = get_connection_record(conn, patient_id, caregiver_id)
    clean_note = (request_note or "").strip()[:240]

    if existing:
        if existing["status"] == "approved":
            raise ValueError("You are already connected with this patient.")
        if existing["status"] == "pending":
            raise ValueError("A connection request for this code is already pending patient approval.")
        # Allow re-requesting after rejection/revocation
        conn.execute(
            """
            UPDATE caregiver_connections
            SET status = 'pending',
                can_manage_vocab = 0,
                can_manage_settings = 0,
                can_view_shared_messages = 1,
                request_note = ?,
                updated_at = datetime('now')
            WHERE id = ?
            """,
            (clean_note, existing["id"]),
        )
        conn.commit()
        return {"id": existing["id"], "status": "pending", "invitation_code": code}

    cur = conn.execute(
        """
        INSERT INTO caregiver_connections
            (patient_id, caregiver_id, status, can_manage_vocab, can_manage_settings,
             can_view_shared_messages, request_note)
        VALUES (?, ?, 'pending', 0, 0, 1, ?)
        """,
        (patient_id, caregiver_id, clean_note),
    )
    conn.commit()
    return {"id": int(cur.lastrowid), "status": "pending", "invitation_code": code}


def list_patient_connections(conn: sqlite3.Connection, patient_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT c.*, u.full_name AS caregiver_name, u.email AS caregiver_email
        FROM caregiver_connections c
        JOIN users u ON u.id = c.caregiver_id
        WHERE c.patient_id = ?
        ORDER BY
            CASE c.status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,
            c.updated_at DESC
        """,
        (patient_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_caregiver_connections(conn: sqlite3.Connection, caregiver_id: int) -> list[dict[str, Any]]:
    """Return caregiver connections WITHOUT exposing private patient info unless approved."""
    rows = conn.execute(
        """
        SELECT
            c.id,
            c.patient_id,
            c.status,
            c.can_manage_vocab,
            c.can_manage_settings,
            c.can_view_shared_messages,
            c.request_note,
            c.created_at,
            c.updated_at,
            CASE WHEN c.status = 'approved' THEN u.full_name ELSE 'Protected Patient Account' END AS patient_name,
            CASE WHEN c.status = 'approved' THEN u.email ELSE '' END AS patient_email,
            CASE WHEN c.status = 'approved' THEN p.preferred_language ELSE '' END AS preferred_language,
            CASE WHEN c.status = 'approved' THEN p.communication_notes ELSE '' END AS communication_notes,
            CASE WHEN c.status = 'approved' THEN p.emergency_contact_name ELSE '' END AS emergency_contact_name,
            CASE WHEN c.status = 'approved' THEN p.emergency_contact_phone ELSE '' END AS emergency_contact_phone,
            p.invitation_code
        FROM caregiver_connections c
        JOIN users u ON u.id = c.patient_id
        LEFT JOIN patient_profiles p ON p.user_id = c.patient_id
        WHERE c.caregiver_id = ?
        ORDER BY
            CASE c.status WHEN 'approved' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,
            c.updated_at DESC
        """,
        (caregiver_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def respond_to_connection(
    conn: sqlite3.Connection,
    patient_id: int,
    connection_id: int,
    action: str,
    can_manage_vocab: bool = False,
    can_manage_settings: bool = False,
    can_view_shared_messages: bool = True,
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM caregiver_connections WHERE id = ? AND patient_id = ?",
        (connection_id, patient_id),
    ).fetchone()
    if not row:
        raise ValueError("Connection request not found.")

    if action == "approve":
        new_status = "approved"
    elif action == "reject":
        new_status = "rejected"
        can_manage_vocab = False
        can_manage_settings = False
        can_view_shared_messages = False
    elif action == "revoke":
        new_status = "revoked"
        can_manage_vocab = False
        can_manage_settings = False
        can_view_shared_messages = False
    elif action == "update":
        if row["status"] != "approved":
            raise ValueError("Permissions can only be updated for approved connections.")
        new_status = "approved"
    else:
        raise ValueError("Invalid connection action.")

    conn.execute(
        """
        UPDATE caregiver_connections
        SET status = ?,
            can_manage_vocab = ?,
            can_manage_settings = ?,
            can_view_shared_messages = ?,
            updated_at = datetime('now')
        WHERE id = ? AND patient_id = ?
        """,
        (
            new_status,
            int(bool(can_manage_vocab)),
            int(bool(can_manage_settings)),
            int(bool(can_view_shared_messages)),
            connection_id,
            patient_id,
        ),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM caregiver_connections WHERE id = ?", (connection_id,)
    ).fetchone()
    return dict(updated)


# ---------------------------------------------------------------------------
# Categories & Vocabulary
# ---------------------------------------------------------------------------

def list_categories(conn: sqlite3.Connection, patient_id: Optional[int]) -> list[dict[str, Any]]:
    if patient_id is None:
        rows = conn.execute(
            """
            SELECT * FROM categories
            WHERE owner_id IS NULL
            ORDER BY sort_order ASC, name ASC
            """
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM categories
            WHERE owner_id IS NULL OR owner_id = ?
            ORDER BY CASE WHEN owner_id IS NULL THEN 0 ELSE 1 END, sort_order ASC, name ASC
            """,
            (patient_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_category(
    conn: sqlite3.Connection,
    patient_id: int,
    name: str,
    icon: str = "chat",
    color: str = "#1d7d7a",
) -> dict[str, Any]:
    clean_name = (name or "").strip()[:40]
    if len(clean_name) < 2:
        raise ValueError("Category name must be at least 2 characters.")
    if icon not in ALLOWED_SYMBOL_ICONS:
        icon = "chat"
    if not re.match(r"^#[0-9a-fA-F]{6}$", color or ""):
        color = "#1d7d7a"
    slug = slugify(clean_name)
    exists = conn.execute(
        "SELECT 1 FROM categories WHERE (owner_id IS NULL OR owner_id = ?) AND slug = ?",
        (patient_id, slug),
    ).fetchone()
    if exists:
        slug = f"{slug}-{patient_id}"
    cur = conn.execute(
        """
        INSERT INTO categories (owner_id, name, slug, icon, color, sort_order, is_emergency)
        VALUES (?, ?, ?, ?, ?, 80, 0)
        """,
        (patient_id, clean_name, slug, icon, color),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM categories WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def delete_category(conn: sqlite3.Connection, patient_id: int, category_id: int) -> None:
    row = conn.execute(
        "SELECT id FROM categories WHERE id = ? AND owner_id = ?",
        (category_id, patient_id),
    ).fetchone()
    if not row:
        raise ValueError("Only custom categories belonging to this patient can be deleted.")
    conn.execute("DELETE FROM categories WHERE id = ? AND owner_id = ?", (category_id, patient_id))
    conn.commit()


def list_vocabulary(
    conn: sqlite3.Connection,
    patient_id: Optional[int],
    category_slug: Optional[str] = None,
    emergency_only: bool = False,
) -> list[dict[str, Any]]:
    params: list[Any] = []
    if patient_id is None:
        where = ["v.owner_id IS NULL"]
    else:
        where = ["(v.owner_id IS NULL OR v.owner_id = ?)"]
        params.append(patient_id)

    if category_slug:
        where.append("c.slug = ?")
        params.append(category_slug)

    if emergency_only:
        where.append("v.is_emergency = 1")

    sql = f"""
        SELECT v.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color,
               CASE WHEN v.owner_id IS NULL THEN 0 ELSE 1 END AS is_custom
        FROM vocabulary v
        JOIN categories c ON c.id = v.category_id
        WHERE {' AND '.join(where)}
        ORDER BY c.sort_order ASC, v.sort_order ASC, v.label ASC
    """
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def create_vocabulary_item(
    conn: sqlite3.Connection,
    patient_id: int,
    created_by: int,
    category_id: int,
    label: str,
    spoken_text: str,
    symbol_icon: str = "chat",
    image_path: str = "",
    is_favourite: bool = False,
    is_emergency: bool = False,
) -> dict[str, Any]:
    clean_label = (label or "").strip()[:40]
    clean_spoken = (spoken_text or "").strip()[:240]
    if not clean_label:
        raise ValueError("Please enter a short button label.")
    if not clean_spoken:
        clean_spoken = clean_label
    cat = conn.execute(
        "SELECT id FROM categories WHERE id = ? AND (owner_id IS NULL OR owner_id = ?)",
        (category_id, patient_id),
    ).fetchone()
    if not cat:
        raise ValueError("Selected category is not available for this account.")
    if symbol_icon not in ALLOWED_SYMBOL_ICONS:
        symbol_icon = "chat"

    cur = conn.execute(
        """
        INSERT INTO vocabulary
            (owner_id, category_id, label, spoken_text, symbol_icon, image_path,
             is_favourite, is_emergency, sort_order, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 90, ?)
        """,
        (
            patient_id,
            category_id,
            clean_label,
            clean_spoken,
            symbol_icon,
            image_path,
            int(bool(is_favourite)),
            int(bool(is_emergency)),
            created_by,
        ),
    )
    conn.commit()
    row = conn.execute(
        """
        SELECT v.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
        FROM vocabulary v
        JOIN categories c ON c.id = v.category_id
        WHERE v.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    return dict(row)


def update_vocabulary_item(
    conn: sqlite3.Connection,
    patient_id: int,
    vocab_id: int,
    category_id: int,
    label: str,
    spoken_text: str,
    symbol_icon: str = "chat",
    image_path: Optional[str] = None,
    is_favourite: bool = False,
    is_emergency: bool = False,
) -> dict[str, Any]:
    existing = conn.execute(
        "SELECT * FROM vocabulary WHERE id = ? AND owner_id = ?", (vocab_id, patient_id)
    ).fetchone()
    if not existing:
        raise ValueError("Only custom vocabulary items belonging to this patient can be edited.")

    clean_label = (label or "").strip()[:40]
    clean_spoken = (spoken_text or "").strip()[:240]
    if not clean_label:
        raise ValueError("Please enter a short button label.")
    if not clean_spoken:
        clean_spoken = clean_label
    cat = conn.execute(
        "SELECT id FROM categories WHERE id = ? AND (owner_id IS NULL OR owner_id = ?)",
        (category_id, patient_id),
    ).fetchone()
    if not cat:
        raise ValueError("Selected category is not available.")
    if symbol_icon not in ALLOWED_SYMBOL_ICONS:
        symbol_icon = existing["symbol_icon"]

    next_image = existing["image_path"] if image_path is None else image_path
    conn.execute(
        """
        UPDATE vocabulary
        SET category_id = ?, label = ?, spoken_text = ?, symbol_icon = ?,
            image_path = ?, is_favourite = ?, is_emergency = ?
        WHERE id = ? AND owner_id = ?
        """,
        (
            category_id,
            clean_label,
            clean_spoken,
            symbol_icon,
            next_image,
            int(bool(is_favourite)),
            int(bool(is_emergency)),
            vocab_id,
            patient_id,
        ),
    )
    conn.commit()
    row = conn.execute(
        """
        SELECT v.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
        FROM vocabulary v
        JOIN categories c ON c.id = v.category_id
        WHERE v.id = ?
        """,
        (vocab_id,),
    ).fetchone()
    return dict(row)


def delete_vocabulary_item(conn: sqlite3.Connection, patient_id: int, vocab_id: int) -> None:
    row = conn.execute(
        "SELECT id FROM vocabulary WHERE id = ? AND owner_id = ?", (vocab_id, patient_id)
    ).fetchone()
    if not row:
        raise ValueError("Only custom vocabulary items belonging to this patient can be deleted.")
    conn.execute("DELETE FROM vocabulary WHERE id = ? AND owner_id = ?", (vocab_id, patient_id))
    conn.commit()


# ---------------------------------------------------------------------------
# Saved Phrases & Explicitly Shared Messages
# ---------------------------------------------------------------------------

def list_saved_phrases(
    conn: sqlite3.Connection,
    patient_id: int,
    favourites_only: bool = False,
    shared_only: bool = False,
) -> list[dict[str, Any]]:
    where = ["patient_id = ?"]
    params: list[Any] = [patient_id]
    if favourites_only:
        where.append("is_favourite = 1")
    if shared_only:
        where.append("is_shared = 1")
    rows = conn.execute(
        f"""
        SELECT * FROM saved_phrases
        WHERE {' AND '.join(where)}
        ORDER BY is_favourite DESC, created_at DESC, id DESC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def create_saved_phrase(
    conn: sqlite3.Connection,
    patient_id: int,
    created_by: int,
    phrase_text: str,
    label: str = "",
    category_label: str = "Personal",
    is_favourite: bool = True,
    is_shared: bool = False,
    source: str = "custom",
) -> dict[str, Any]:
    clean_text = (phrase_text or "").strip()[:320]
    if not clean_text:
        raise ValueError("Please enter a phrase to save.")
    clean_label = (label or clean_text[:36]).strip()[:60]
    if source not in ("custom", "board", "pain_map", "emergency"):
        source = "custom"
    cur = conn.execute(
        """
        INSERT INTO saved_phrases
            (patient_id, label, phrase_text, category_label, is_favourite, is_shared, source, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            patient_id,
            clean_label,
            clean_text,
            (category_label or "Personal").strip()[:40],
            int(bool(is_favourite)),
            int(bool(is_shared)),
            source,
            created_by,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM saved_phrases WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def update_saved_phrase(
    conn: sqlite3.Connection, patient_id: int, phrase_id: int, **updates: Any
) -> dict[str, Any]:
    existing = conn.execute(
        "SELECT * FROM saved_phrases WHERE id = ? AND patient_id = ?", (phrase_id, patient_id)
    ).fetchone()
    if not existing:
        raise ValueError("Saved phrase not found.")
    label = str(updates.get("label", existing["label"])).strip()[:60]
    phrase_text = str(updates.get("phrase_text", existing["phrase_text"])).strip()[:320]
    if not phrase_text:
        raise ValueError("Phrase text cannot be empty.")
    category_label = str(updates.get("category_label", existing["category_label"])).strip()[:40]
    is_favourite = int(bool(updates.get("is_favourite", existing["is_favourite"])))
    is_shared = int(bool(updates.get("is_shared", existing["is_shared"])))
    conn.execute(
        """
        UPDATE saved_phrases
        SET label = ?, phrase_text = ?, category_label = ?, is_favourite = ?, is_shared = ?
        WHERE id = ? AND patient_id = ?
        """,
        (label, phrase_text, category_label, is_favourite, is_shared, phrase_id, patient_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM saved_phrases WHERE id = ?", (phrase_id,)).fetchone()
    return dict(row)


def delete_saved_phrase(conn: sqlite3.Connection, patient_id: int, phrase_id: int) -> None:
    cur = conn.execute(
        "DELETE FROM saved_phrases WHERE id = ? AND patient_id = ?", (phrase_id, patient_id)
    )
    if cur.rowcount == 0:
        raise ValueError("Saved phrase not found.")
    conn.commit()


def create_shared_message(
    conn: sqlite3.Connection,
    patient_id: int,
    message_text: str,
    message_type: str = "board",
) -> dict[str, Any]:
    clean_text = (message_text or "").strip()[:400]
    if not clean_text:
        raise ValueError("Message cannot be empty.")
    if message_type not in ("board", "custom", "pain_map", "emergency", "phrase"):
        message_type = "board"
    cur = conn.execute(
        """
        INSERT INTO shared_messages (patient_id, message_text, message_type)
        VALUES (?, ?, ?)
        """,
        (patient_id, clean_text, message_type),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM shared_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def list_shared_messages(
    conn: sqlite3.Connection, patient_id: int, limit: int = 25
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM shared_messages
        WHERE patient_id = ?
        ORDER BY shared_at DESC, id DESC
        LIMIT ?
        """,
        (patient_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def delete_shared_message(conn: sqlite3.Connection, patient_id: int, message_id: int) -> None:
    conn.execute(
        "DELETE FROM shared_messages WHERE id = ? AND patient_id = ?", (message_id, patient_id)
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Pain Reports
# ---------------------------------------------------------------------------

PAIN_AREAS = {
    "head": "head",
    "chest": "chest",
    "stomach": "stomach",
    "back": "back",
    "arms": "arms",
    "hands": "hands",
    "legs": "legs",
    "feet": "feet",
}

PAIN_LEVELS = {
    1: ("No pain", "feels comfortable with no pain"),
    2: ("Mild pain", "hurts a little"),
    3: ("Moderate pain", "hurts moderately"),
    4: ("Severe pain", "hurts a lot"),
    5: ("Very severe pain", "hurts very badly right now"),
}

PAIN_SENSATIONS = {
    "none": "",
    "burning": "burning",
    "sharp": "sharp",
    "dull": "dull",
    "throbbing": "throbbing",
    "other": "unusual",
}


def build_pain_sentence(body_area: str, pain_level: int, sensation: str = "") -> str:
    area_key = (body_area or "").strip().lower()
    area_label = PAIN_AREAS.get(area_key, "body")
    plural = area_key in ("arms", "hands", "legs", "feet")
    verb = "feel" if plural else "feels"
    level_int = int(pain_level) if int(pain_level) in PAIN_LEVELS else 3
    sens_key = (sensation or "").strip().lower()
    sens_word = PAIN_SENSATIONS.get(sens_key, "")

    if level_int == 1:
        return f"My {area_label} {verb} comfortable, with no pain."

    hurts_phrase = {
        2: "hurt a little" if plural else "hurts a little",
        3: "hurt moderately" if plural else "hurts moderately",
        4: "hurt a lot" if plural else "hurts a lot",
        5: "hurt very badly right now" if plural else "hurts very badly right now",
    }[level_int]

    if sens_word:
        if sens_key == "other":
            return f"My {area_label} {hurts_phrase}. It has another type of discomfort."
        return f"My {area_label} {hurts_phrase}, with a {sens_word} feeling."
    return f"My {area_label} {hurts_phrase}."


def create_pain_report(
    conn: sqlite3.Connection,
    patient_id: int,
    body_area: str,
    pain_level: int,
    sensation: str,
    share_with_caregiver: bool = False,
) -> dict[str, Any]:
    area_key = (body_area or "").strip().lower()
    if area_key not in PAIN_AREAS:
        raise ValueError("Please select a valid body area.")
    try:
        level_int = int(pain_level)
    except (TypeError, ValueError):
        raise ValueError("Please select a pain level from 1 to 5.")
    if level_int not in PAIN_LEVELS:
        raise ValueError("Pain level must be between 1 and 5.")
    sens_key = (sensation or "none").strip().lower()
    if sens_key not in PAIN_SENSATIONS:
        sens_key = "other"

    level_label = PAIN_LEVELS[level_int][0]
    message = build_pain_sentence(area_key, level_int, sens_key)
    cur = conn.execute(
        """
        INSERT INTO pain_reports
            (patient_id, body_area, pain_level, pain_level_label, sensation, generated_message, is_shared)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (patient_id, area_key, level_int, level_label, sens_key, message, int(bool(share_with_caregiver))),
    )
    if share_with_caregiver:
        conn.execute(
            """
            INSERT INTO shared_messages (patient_id, message_text, message_type)
            VALUES (?, ?, 'pain_map')
            """,
            (patient_id, message),
        )
    conn.commit()
    row = conn.execute("SELECT * FROM pain_reports WHERE id = ?", (cur.lastrowid,)).fetchone()
    return dict(row)


def list_pain_reports(
    conn: sqlite3.Connection, patient_id: int, shared_only: bool = False, limit: int = 12
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM pain_reports WHERE patient_id = ?"
    params: list[Any] = [patient_id]
    if shared_only:
        sql += " AND is_shared = 1"
    sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def build_offline_bundle(conn: sqlite3.Connection, patient_id: Optional[int]) -> dict[str, Any]:
    """Assemble essential communication content for LocalStorage offline access."""
    categories = list_categories(conn, patient_id)
    vocabulary = list_vocabulary(conn, patient_id)
    emergency = list_vocabulary(conn, patient_id, emergency_only=True)
    phrases = list_saved_phrases(conn, patient_id) if patient_id else []
    settings = get_accessibility_settings(conn, patient_id) if patient_id else {
        "button_size": "large",
        "text_size": "medium",
        "theme": "light",
        "speech_rate": 0.9,
        "speech_lang": "en-US",
        "speech_voice": "",
        "interaction_mode": "standard",
    }
    return {
        "categories": categories,
        "vocabulary": vocabulary,
        "emergency": emergency,
        "saved_phrases": phrases,
        "settings": settings,
    }
