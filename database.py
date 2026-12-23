"""SQLite database initialization and seed data for SayWell."""

from __future__ import annotations

import os
import secrets
import sqlite3
import string
from pathlib import Path
from typing import Optional

from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("SAYWELL_DB_PATH", str(DATA_DIR / "saywell.db")))


def get_db_path() -> Path:
    return DB_PATH


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and dict-like rows enabled."""
    target = Path(db_path) if db_path else get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def generate_invitation_code(conn: Optional[sqlite3.Connection] = None) -> str:
    """Generate a unique, easy-to-read invitation code like SW-AB12-CD34."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for _ in range(25):
        part1 = "".join(secrets.choice(alphabet) for _ in range(4))
        part2 = "".join(secrets.choice(alphabet) for _ in range(4))
        code = f"SW-{part1}-{part2}"
        if conn is None:
            return code
        exists = conn.execute(
            "SELECT 1 FROM patient_profiles WHERE invitation_code = ?", (code,)
        ).fetchone()
        if not exists:
            return code
    return "SW-" + "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(8))


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('patient', 'caregiver')),
    is_demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS patient_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    invitation_code TEXT NOT NULL UNIQUE,
    preferred_language TEXT NOT NULL DEFAULT 'en-US',
    emergency_contact_name TEXT NOT NULL DEFAULT '',
    emergency_contact_phone TEXT NOT NULL DEFAULT '',
    communication_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS caregiver_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    caregiver_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'revoked')),
    can_manage_vocab INTEGER NOT NULL DEFAULT 0,
    can_manage_settings INTEGER NOT NULL DEFAULT 0,
    can_view_shared_messages INTEGER NOT NULL DEFAULT 1,
    request_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (patient_id, caregiver_id)
);

CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    slug TEXT NOT NULL,
    icon TEXT NOT NULL DEFAULT 'chat',
    color TEXT NOT NULL DEFAULT '#1d7d7a',
    sort_order INTEGER NOT NULL DEFAULT 50,
    is_emergency INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS vocabulary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    spoken_text TEXT NOT NULL,
    symbol_icon TEXT NOT NULL DEFAULT 'chat',
    image_path TEXT NOT NULL DEFAULT '',
    is_favourite INTEGER NOT NULL DEFAULT 0,
    is_emergency INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 50,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS saved_phrases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    label TEXT NOT NULL DEFAULT '',
    phrase_text TEXT NOT NULL,
    category_label TEXT NOT NULL DEFAULT 'Personal',
    is_favourite INTEGER NOT NULL DEFAULT 1,
    is_shared INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'custom'
        CHECK (source IN ('custom', 'board', 'pain_map', 'emergency')),
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS shared_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    message_text TEXT NOT NULL,
    message_type TEXT NOT NULL DEFAULT 'board'
        CHECK (message_type IN ('board', 'custom', 'pain_map', 'emergency', 'phrase')),
    shared_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS accessibility_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    button_size TEXT NOT NULL DEFAULT 'large'
        CHECK (button_size IN ('small', 'medium', 'large')),
    text_size TEXT NOT NULL DEFAULT 'medium'
        CHECK (text_size IN ('small', 'medium', 'large', 'xlarge')),
    theme TEXT NOT NULL DEFAULT 'light'
        CHECK (theme IN ('light', 'dark')),
    speech_rate REAL NOT NULL DEFAULT 0.9,
    speech_lang TEXT NOT NULL DEFAULT 'en-US',
    speech_voice TEXT NOT NULL DEFAULT '',
    interaction_mode TEXT NOT NULL DEFAULT 'standard'
        CHECK (interaction_mode IN ('simple', 'standard')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS pain_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body_area TEXT NOT NULL,
    pain_level INTEGER NOT NULL CHECK (pain_level BETWEEN 1 AND 5),
    pain_level_label TEXT NOT NULL,
    sensation TEXT NOT NULL,
    generated_message TEXT NOT NULL,
    is_shared INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS emergency_contacts (
    contact_id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    caregiver_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    contact_name TEXT NOT NULL,
    relationship TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    priority_order INTEGER NOT NULL DEFAULT 1,
    role_tier TEXT NOT NULL DEFAULT 'secondary'
        CHECK (role_tier IN ('primary', 'secondary', 'other')),
    is_authorized INTEGER NOT NULL DEFAULT 1,
    notify_sms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS emergency_alerts (
    alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    emergency_type TEXT NOT NULL,
    emergency_label TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    client_request_id TEXT UNIQUE,
    escalation_timeout_seconds INTEGER NOT NULL DEFAULT 30,
    current_priority_notified INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'delivered', 'acknowledged', 'resolved', 'unresolved', 'cancelled')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    acknowledged_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    acknowledged_at TEXT,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS emergency_recipients (
    recipient_id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER NOT NULL REFERENCES emergency_alerts(alert_id) ON DELETE CASCADE,
    contact_id INTEGER REFERENCES emergency_contacts(contact_id) ON DELETE SET NULL,
    caregiver_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    recipient_name TEXT NOT NULL,
    recipient_phone TEXT NOT NULL DEFAULT '',
    priority_order INTEGER NOT NULL DEFAULT 1,
    role_tier TEXT NOT NULL DEFAULT 'secondary',
    channel TEXT NOT NULL DEFAULT 'in_app',
    delivery_status TEXT NOT NULL DEFAULT 'queued'
        CHECK (delivery_status IN ('queued', 'delivered', 'failed', 'skipped_unauthorized')),
    notified_at TEXT,
    delivered_at TEXT,
    acknowledged_at TEXT,
    acknowledged_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    escalation_due_at TEXT,
    sms_status TEXT NOT NULL DEFAULT 'not_requested'
);

CREATE TABLE IF NOT EXISTS emergency_audit_log (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER REFERENCES emergency_alerts(alert_id) ON DELETE CASCADE,
    actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_role TEXT NOT NULL DEFAULT 'system',
    event_type TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS push_subscriptions (
    sub_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL UNIQUE,
    p256dh TEXT NOT NULL DEFAULT '',
    auth TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_vocab_category ON vocabulary(category_id);
CREATE INDEX IF NOT EXISTS idx_vocab_owner ON vocabulary(owner_id);
CREATE INDEX IF NOT EXISTS idx_saved_patient ON saved_phrases(patient_id);
CREATE INDEX IF NOT EXISTS idx_shared_patient ON shared_messages(patient_id);
CREATE INDEX IF NOT EXISTS idx_conn_patient ON caregiver_connections(patient_id);
CREATE INDEX IF NOT EXISTS idx_conn_caregiver ON caregiver_connections(caregiver_id);
CREATE INDEX IF NOT EXISTS idx_pain_patient ON pain_reports(patient_id);
CREATE INDEX IF NOT EXISTS idx_emg_contacts_patient ON emergency_contacts(patient_id, priority_order);
CREATE INDEX IF NOT EXISTS idx_emg_alerts_patient ON emergency_alerts(patient_id, status);
CREATE INDEX IF NOT EXISTS idx_emg_recip_alert ON emergency_recipients(alert_id, priority_order);
CREATE INDEX IF NOT EXISTS idx_emg_recip_caregiver ON emergency_recipients(caregiver_id, delivery_status);
CREATE INDEX IF NOT EXISTS idx_emg_audit_alert ON emergency_audit_log(alert_id);
"""


DEFAULT_CATEGORIES = [
    ("Food", "food", "food", "#2c8c6f", 1, 0),
    ("Water", "water", "water", "#1d7d8f", 2, 0),
    ("Feelings", "feelings", "happy", "#3f7ea6", 3, 0),
    ("Health", "health", "health", "#26867f", 4, 0),
    ("Pain", "pain", "pain", "#b84a4a", 5, 0),
    ("Help", "help", "help", "#c76c2a", 6, 0),
    ("Family", "family", "family", "#5c6f9c", 7, 0),
    ("Daily Activities", "daily-activities", "activity", "#4b855f", 8, 0),
    ("Yes / No", "yes-no", "yesno", "#2b6f6a", 9, 0),
    ("Emergency", "emergency", "emergency", "#a83232", 10, 1),
]

DEFAULT_VOCABULARY = [
    # Food
    ("food", "Hungry", "I am hungry.", "food", 0, 0, 1),
    ("food", "Meal", "I would like something to eat, please.", "meal", 0, 0, 2),
    ("food", "Snack", "Can I have a light snack, please?", "snack", 0, 0, 3),
    ("food", "Fruit", "I would like some fruit, please.", "fruit", 0, 0, 4),
    ("food", "Tea / Warm Drink", "I would like a warm drink, please.", "tea", 0, 0, 5),
    ("food", "Full", "I am full, thank you.", "check", 0, 0, 6),
    # Water
    ("water", "Water", "I need water, please.", "water", 1, 0, 1),
    ("water", "Cold Water", "Can I have cold water, please?", "water", 0, 0, 2),
    ("water", "Warm Water", "Can I have warm water, please?", "tea", 0, 0, 3),
    ("water", "Thirsty", "I am thirsty.", "water", 0, 0, 4),
    ("water", "Sip", "Just a small sip of water, please.", "water", 0, 0, 5),
    ("water", "Refill", "Please refill my glass.", "water", 0, 0, 6),
    # Feelings
    ("feelings", "Happy", "I am feeling happy.", "happy", 0, 0, 1),
    ("feelings", "Tired", "I am feeling tired.", "sleep", 0, 0, 2),
    ("feelings", "Anxious", "I am feeling worried or anxious.", "worried", 0, 0, 3),
    ("feelings", "Sad", "I am feeling sad.", "sad", 0, 0, 4),
    ("feelings", "Calm", "I am feeling calm right now.", "calm", 0, 0, 5),
    ("feelings", "Thank You", "Thank you for helping me.", "heart", 1, 0, 6),
    # Health
    ("health", "Medicine", "It is time for my medicine.", "medicine", 0, 0, 1),
    ("health", "Dizzy", "I am feeling dizzy.", "dizzy", 0, 0, 2),
    ("health", "Cold", "I am feeling cold.", "cold", 0, 0, 3),
    ("health", "Too Warm", "I am feeling too warm.", "warm", 0, 0, 4),
    ("health", "Short of Breath", "I am having trouble catching my breath.", "lungs", 0, 1, 5),
    ("health", "Rest", "I need to rest quietly.", "sleep", 0, 0, 6),
    # Pain
    ("pain", "In Pain", "I am in pain.", "pain", 0, 1, 1),
    ("pain", "Head Hurts", "My head hurts.", "headache", 0, 0, 2),
    ("pain", "Stomach Hurts", "My stomach hurts.", "stomach", 0, 0, 3),
    ("pain", "Back Hurts", "My back hurts.", "pain", 0, 0, 4),
    ("pain", "Hurts a Lot", "It hurts a lot right now.", "alert", 0, 1, 5),
    ("pain", "Feels Better", "The pain feels better now.", "calm", 0, 0, 6),
    # Help
    ("help", "Help Please", "I need help, please.", "help", 1, 1, 1),
    ("help", "Come Here", "Please come here for a moment.", "hand", 0, 0, 2),
    ("help", "Wait a Moment", "Please wait a moment, I am still typing.", "clock", 1, 0, 3),
    ("help", "Repeat Please", "Could you please say that again slowly?", "repeat", 0, 0, 4),
    ("help", "Fix Position", "Please help me adjust my position.", "move", 0, 0, 5),
    ("help", "Glasses", "Please pass my glasses.", "glasses", 0, 0, 6),
    # Family
    ("family", "Call Family", "Please call my family.", "family", 1, 1, 1),
    ("family", "Mom / Dad", "I would like to talk to my parents.", "family", 0, 0, 2),
    ("family", "Spouse / Partner", "Please ask my partner to come in.", "heart", 0, 0, 3),
    ("family", "Child", "I would like to speak with my child.", "family", 0, 0, 4),
    ("family", "Friend", "Please message my friend.", "phone", 0, 0, 5),
    ("family", "Miss You", "I miss you and am glad you are here.", "heart", 0, 0, 6),
    # Daily Activities
    ("daily-activities", "Bathroom", "I need to use the bathroom, please.", "bathroom", 1, 0, 1),
    ("daily-activities", "Sleep", "I am ready to sleep now.", "sleep", 0, 0, 2),
    ("daily-activities", "Sit Up", "Please help me sit up.", "move", 0, 0, 3),
    ("daily-activities", "Walk", "I would like to go for a short walk.", "activity", 0, 0, 4),
    ("daily-activities", "Lights Off", "Please dim or turn off the lights.", "moon", 0, 0, 5),
    ("daily-activities", "TV / Music", "Please turn on some calm music or TV.", "music", 0, 0, 6),
    # Yes / No
    ("yes-no", "Yes", "Yes.", "yes", 1, 0, 1),
    ("yes-no", "No", "No.", "no", 1, 0, 2),
    ("yes-no", "Please", "Please.", "hand", 0, 0, 3),
    ("yes-no", "Maybe", "Maybe, I am not sure yet.", "question", 0, 0, 4),
    ("yes-no", "Okay", "Okay, I understand.", "check", 0, 0, 5),
    ("yes-no", "Not Now", "Not right now, thank you.", "stop", 0, 0, 6),
    # Emergency
    ("emergency", "I Need Help", "I need help immediately.", "emergency", 1, 1, 1),
    ("emergency", "Call My Family", "Please call my family right away.", "family", 1, 1, 2),
    ("emergency", "Not Feeling Well", "I am not feeling well.", "health", 1, 1, 3),
    ("emergency", "Medical Assistance", "I need medical assistance.", "medical", 1, 1, 4),
    ("emergency", "I Am In Pain", "I am in severe pain right now.", "pain", 1, 1, 5),
]


def seed_default_vocabulary(conn: sqlite3.Connection) -> None:
    """Ensure built-in categories and vocabulary exist without duplicating rows."""
    slug_to_id: dict[str, int] = {}
    for name, slug, icon, color, sort_order, is_emergency in DEFAULT_CATEGORIES:
        row = conn.execute(
            "SELECT id FROM categories WHERE owner_id IS NULL AND slug = ?", (slug,)
        ).fetchone()
        if row:
            slug_to_id[slug] = int(row["id"])
        else:
            cur = conn.execute(
                """
                INSERT INTO categories (owner_id, name, slug, icon, color, sort_order, is_emergency)
                VALUES (NULL, ?, ?, ?, ?, ?, ?)
                """,
                (name, slug, icon, color, sort_order, is_emergency),
            )
            slug_to_id[slug] = int(cur.lastrowid)

    for cat_slug, label, spoken_text, symbol_icon, is_fav, is_emg, sort_order in DEFAULT_VOCABULARY:
        cat_id = slug_to_id[cat_slug]
        exists = conn.execute(
            """
            SELECT 1 FROM vocabulary
            WHERE owner_id IS NULL AND category_id = ? AND label = ?
            """,
            (cat_id, label),
        ).fetchone()
        if not exists:
            conn.execute(
                """
                INSERT INTO vocabulary
                    (owner_id, category_id, label, spoken_text, symbol_icon, image_path,
                     is_favourite, is_emergency, sort_order, created_by)
                VALUES (NULL, ?, ?, ?, ?, '', ?, ?, ?, NULL)
                """,
                (cat_id, label, spoken_text, symbol_icon, is_fav, is_emg, sort_order),
            )


def seed_demo_accounts(conn: sqlite3.Connection) -> None:
    """Seed clearly labelled demonstration accounts for immediate testing."""
    existing_users = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
    if existing_users > 0:
        return

    # Demo Patient 1: Maya Nair (already connected to Arjun Rao, pending request from Lina Joseph)
    cur = conn.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role, is_demo)
        VALUES (?, ?, ?, 'patient', 1)
        """,
        ("Maya Nair (Demo)", "maya.patient@saywell.demo", generate_password_hash("SayWellPatient!2026")),
    )
    maya_id = int(cur.lastrowid)
    conn.execute(
        """
        INSERT INTO patient_profiles
            (user_id, invitation_code, preferred_language, emergency_contact_name,
             emergency_contact_phone, communication_notes)
        VALUES (?, 'SW-MAYA-2026', 'en-US', 'Arjun Rao', '+91 98000 00101',
                'Prefers short clear sentences and extra time to confirm.')
        """,
        (maya_id,),
    )
    conn.execute(
        """
        INSERT INTO accessibility_settings
            (user_id, button_size, text_size, theme, speech_rate, speech_lang, speech_voice, interaction_mode)
        VALUES (?, 'large', 'medium', 'light', 0.9, 'en-US', '', 'standard')
        """,
        (maya_id,),
    )

    # Demo Patient 2: Priya Menon (unconnected, ready to test invitation code request)
    cur = conn.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role, is_demo)
        VALUES (?, ?, ?, 'patient', 1)
        """,
        ("Priya Menon (Demo)", "priya.patient@saywell.demo", generate_password_hash("SayWellPriya!2026")),
    )
    priya_id = int(cur.lastrowid)
    conn.execute(
        """
        INSERT INTO patient_profiles
            (user_id, invitation_code, preferred_language, emergency_contact_name,
             emergency_contact_phone, communication_notes)
        VALUES (?, 'SW-PRIYA-2026', 'en-US', 'Home Support', '+91 98000 00102',
                'Demonstration profile for testing patient-caregiver invitation requests.')
        """,
        (priya_id,),
    )
    conn.execute(
        """
        INSERT INTO accessibility_settings
            (user_id, button_size, text_size, theme, speech_rate, speech_lang, speech_voice, interaction_mode)
        VALUES (?, 'large', 'large', 'light', 0.85, 'en-US', '', 'simple')
        """,
        (priya_id,),
    )

    # Demo Caregiver 1: Arjun Rao (approved for Maya with vocab + settings permissions)
    cur = conn.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role, is_demo)
        VALUES (?, ?, ?, 'caregiver', 1)
        """,
        ("Arjun Rao (Demo)", "arjun.caregiver@saywell.demo", generate_password_hash("SayWellCare!2026")),
    )
    arjun_id = int(cur.lastrowid)

    # Demo Caregiver 2: Lina Joseph (pending request on Maya's account for easy approval testing)
    cur = conn.execute(
        """
        INSERT INTO users (full_name, email, password_hash, role, is_demo)
        VALUES (?, ?, ?, 'caregiver', 1)
        """,
        ("Lina Joseph (Demo)", "lina.caregiver@saywell.demo", generate_password_hash("SayWellLina!2026")),
    )
    lina_id = int(cur.lastrowid)

    conn.execute(
        """
        INSERT INTO caregiver_connections
            (patient_id, caregiver_id, status, can_manage_vocab, can_manage_settings,
             can_view_shared_messages, request_note)
        VALUES (?, ?, 'approved', 1, 1, 1, 'Family caregiver helping set up daily phrases.')
        """,
        (maya_id, arjun_id),
    )
    conn.execute(
        """
        INSERT INTO caregiver_connections
            (patient_id, caregiver_id, status, can_manage_vocab, can_manage_settings,
             can_view_shared_messages, request_note)
        VALUES (?, ?, 'pending', 0, 0, 1, 'Weekend support caregiver requesting access to shared phrases.')
        """,
        (maya_id, lina_id),
    )

    # Sample personal vocabulary for Maya
    family_cat = conn.execute(
        "SELECT id FROM categories WHERE owner_id IS NULL AND slug = 'family'"
    ).fetchone()["id"]
    food_cat = conn.execute(
        "SELECT id FROM categories WHERE owner_id IS NULL AND slug = 'food'"
    ).fetchone()["id"]
    conn.executemany(
        """
        INSERT INTO vocabulary
            (owner_id, category_id, label, spoken_text, symbol_icon, image_path,
             is_favourite, is_emergency, sort_order, created_by)
        VALUES (?, ?, ?, ?, ?, '', ?, 0, 90, ?)
        """,
        [
            (maya_id, family_cat, "Call Arjun", "Please call Arjun when you have a minute.", "phone", 1, maya_id),
            (maya_id, food_cat, "Ginger Tea", "I would love a warm cup of ginger tea, please.", "tea", 1, arjun_id),
        ],
    )

    # Sample saved phrases for Maya
    conn.executemany(
        """
        INSERT INTO saved_phrases
            (patient_id, label, phrase_text, category_label, is_favourite, is_shared, source, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (maya_id, "Warm Water", "Could I have a glass of warm water, please?", "Water", 1, 1, "custom", maya_id),
            (maya_id, "Extra Time", "Thank you for waiting. I need a few seconds to reply.", "Help", 1, 1, "custom", maya_id),
            (maya_id, "Private Note", "I would like some quiet time to read.", "Daily Activities", 1, 0, "custom", maya_id),
            (maya_id, "Evening Walk", "Let us sit on the balcony for ten minutes.", "Daily Activities", 0, 1, "board", maya_id),
        ],
    )

    # Sample explicitly shared messages from Maya
    conn.executemany(
        """
        INSERT INTO shared_messages (patient_id, message_text, message_type)
        VALUES (?, ?, ?)
        """,
        [
            (maya_id, "I need water, please.", "board"),
            (maya_id, "My back feels mildly sore with a dull sensation.", "pain_map"),
        ],
    )

    # Sample saved phrase for Priya
    conn.execute(
        """
        INSERT INTO saved_phrases
            (patient_id, label, phrase_text, category_label, is_favourite, is_shared, source, created_by)
        VALUES (?, 'Morning Greeting', 'Good morning! Please give me a moment to answer.', 'Feelings', 1, 0, 'custom', ?)
        """,
        (priya_id, priya_id),
    )


def migrate_sos_schema(conn: sqlite3.Connection) -> None:
    """Safely upgrade existing SayWell databases with SOS columns & demo escalation contacts."""
    cols = {
        r["name"] for r in conn.execute("PRAGMA table_info(patient_profiles)").fetchall()
    }
    if "sos_timeout_seconds" not in cols:
        conn.execute(
            "ALTER TABLE patient_profiles ADD COLUMN sos_timeout_seconds INTEGER NOT NULL DEFAULT 30"
        )

    # Upgrade emergency_alerts CHECK constraint to include 'resolved' if an older DB exists
    tbl_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='emergency_alerts'"
    ).fetchone()
    if tbl_sql_row and "'resolved'" not in (tbl_sql_row["sql"] or ""):
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.executescript(
            """
            CREATE TABLE emergency_alerts_new (
                alert_id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                emergency_type TEXT NOT NULL,
                emergency_label TEXT NOT NULL,
                message TEXT NOT NULL DEFAULT '',
                client_request_id TEXT UNIQUE,
                escalation_timeout_seconds INTEGER NOT NULL DEFAULT 30,
                current_priority_notified INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'delivered', 'acknowledged', 'resolved', 'unresolved', 'cancelled')),
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                acknowledged_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                acknowledged_at TEXT,
                resolved_at TEXT
            );
            INSERT INTO emergency_alerts_new
                (alert_id, patient_id, emergency_type, emergency_label, message,
                 client_request_id, escalation_timeout_seconds, current_priority_notified,
                 status, created_at, acknowledged_by, acknowledged_at, resolved_at)
            SELECT alert_id, patient_id, emergency_type, emergency_label, message,
                   client_request_id, escalation_timeout_seconds, current_priority_notified,
                   status, created_at, acknowledged_by, acknowledged_at, resolved_at
            FROM emergency_alerts;
            DROP TABLE emergency_alerts;
            ALTER TABLE emergency_alerts_new RENAME TO emergency_alerts;
            CREATE INDEX IF NOT EXISTS idx_emg_alerts_patient ON emergency_alerts(patient_id, status);
            """
        )
        conn.execute("PRAGMA foreign_keys = ON;")

    # Ensure secondary demo caregiver exists for Maya (idempotent, never touches real users)
    maya = conn.execute(
        "SELECT id FROM users WHERE email = 'maya.patient@saywell.demo'"
    ).fetchone()
    arjun = conn.execute(
        "SELECT id FROM users WHERE email = 'arjun.caregiver@saywell.demo'"
    ).fetchone()
    meera = conn.execute(
        "SELECT id FROM users WHERE email = 'meera.caregiver@saywell.demo'"
    ).fetchone()

    if not meera and maya:
        cur = conn.execute(
            """
            INSERT INTO users (full_name, email, password_hash, role, is_demo)
            VALUES (?, ?, ?, 'caregiver', 1)
            """,
            ("Meera Kulkarni (Demo)", "meera.caregiver@saywell.demo", generate_password_hash("SayWellMeera!2026")),
        )
        meera_id = int(cur.lastrowid)
    else:
        meera_id = int(meera["id"]) if meera else None

    if maya and meera_id:
        conn.execute(
            """
            INSERT OR IGNORE INTO caregiver_connections
                (patient_id, caregiver_id, status, can_manage_vocab, can_manage_settings,
                 can_view_shared_messages, request_note)
            VALUES (?, ?, 'approved', 0, 0, 1, 'Secondary emergency backup caregiver.')
            """,
            (int(maya["id"]), meera_id),
        )

    # Seed Maya's Primary + Secondary emergency contacts if none exist yet
    if maya:
        existing_ec = conn.execute(
            "SELECT COUNT(*) AS cnt FROM emergency_contacts WHERE patient_id = ?",
            (int(maya["id"]),),
        ).fetchone()["cnt"]
        if existing_ec == 0:
            if arjun:
                conn.execute(
                    """
                    INSERT INTO emergency_contacts
                        (patient_id, caregiver_id, contact_name, relationship, phone,
                         priority_order, role_tier, is_authorized, notify_sms)
                    VALUES (?, ?, 'Arjun Rao (Demo)', 'Primary Family Caregiver', '+91 98000 00101',
                            1, 'primary', 1, 1)
                    """,
                    (int(maya["id"]), int(arjun["id"])),
                )
            if meera_id:
                conn.execute(
                    """
                    INSERT INTO emergency_contacts
                        (patient_id, caregiver_id, contact_name, relationship, phone,
                         priority_order, role_tier, is_authorized, notify_sms)
                    VALUES (?, ?, 'Meera Kulkarni (Demo)', 'Secondary Backup Caregiver', '+91 98000 00103',
                            2, 'secondary', 1, 1)
                    """,
                    (int(maya["id"]), meera_id),
                )


def init_db(db_path: Optional[Path] = None) -> None:
    """Initialize tables, default symbols, and demo accounts idempotently."""
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        seed_default_vocabulary(conn)
        seed_demo_accounts(conn)
        migrate_sos_schema(conn)
        conn.commit()
    finally:
        conn.close()
