"""SayWell - Affordable Assistive Communication Tool for Speech Disabilities.

Flask backend with SQLite database, role-based access control, CSRF protection,
offline PWA support, and accessible REST endpoints.
"""

from __future__ import annotations

import csv
import io
import os
import secrets
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Optional

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    stream_with_context,
    url_for,
)
import json
import queue
from werkzeug.utils import secure_filename

import models
import notifications
import sos_service
from database import BASE_DIR, get_connection, init_db

UPLOAD_DIR = BASE_DIR / "static" / "uploads"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}

LANGUAGES = [
    ("te-IN", "Telugu (తెలుగు)"),
    ("hi-IN", "Hindi (हिन्दी)"),
    ("en-IN", "English (India)"),
    ("en-US", "English (US)"),
    ("en-GB", "English (UK)"),
    ("ta-IN", "Tamil (தமிழ்)"),
    ("ml-IN", "Malayalam (മലയാളം)"),
    ("es-ES", "Spanish (Español)"),
    ("fr-FR", "French (Français)"),
]

TESTING_TEMPLATE_ROWS = [
    ("TC-01: Patient registration and login",
     "New patient account is created with hashed password, receives a unique invitation code, and can log in and reach the Patient Dashboard.",
     "", "Pending", ""),
    ("TC-02: Caregiver registration and login",
     "New caregiver account is created and logs in to Caregiver Dashboard without seeing any private patient data.",
     "", "Pending", ""),
    ("TC-03: Patient-caregiver approval",
     "Caregiver submits invitation code -> Patient sees pending request -> Patient approves with chosen permissions -> Caregiver sees only explicitly shared messages and permitted tools.",
     "", "Pending", ""),
    ("TC-04: Symbol selection",
     "Selecting category tabs filters large symbol buttons with clear icons and labels; clicking a symbol adds its phrase to the message builder.",
     "", "Pending", ""),
    ("TC-05: Message creation",
     "Combining symbols (e.g., Water + Please) or typing custom text builds a clear message; Remove Last and Clear Message work accurately.",
     "", "Pending", ""),
    ("TC-06: Text-to-Speech playback",
     "Speak Message plays audio only on user click; Stop, Repeat, speed control, language, and voice selection respond properly.",
     "", "Pending", ""),
    ("TC-07: Custom vocabulary addition",
     "Patient (or approved caregiver with permission) adds, edits, and deletes custom words/phrases/categories and uploads a familiar image.",
     "", "Pending", ""),
    ("TC-08: Pain body map message generation",
     "Selecting a body area, pain level (1-5), and sensation produces a first-person sentence with no diagnosis or medical advice, ready to speak.",
     "", "Pending", ""),
    ("TC-09: Accessibility settings",
     "Changing button size, text size, light/dark theme, speech speed, language, voice, and Simple/Standard mode persists across pages and reloads.",
     "", "Pending", ""),
    ("TC-10: Offline access to saved phrases",
     "After visiting SayWell online once, disconnecting shows the Offline indicator, keeps core symbols and saved phrases available via LocalStorage/Service Worker, and allows building basic messages.",
     "", "Pending", ""),
]


def create_app(test_config: Optional[dict[str, Any]] = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("SAYWELL_SECRET_KEY", "saywell-dev-secret-change-in-production"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=3 * 1024 * 1024,  # 3 MB max upload
        UPLOAD_FOLDER=str(UPLOAD_DIR),
    )
    if test_config:
        app.config.update(test_config)

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    db_path = Path(app.config["DB_PATH"]) if "DB_PATH" in app.config else None
    init_db(db_path)

    if not app.config.get("TESTING") and not app.config.get("DISABLE_SOS_SCHEDULER"):
        sos_service.start_escalation_scheduler(lambda: get_connection(db_path), interval_seconds=5)

    # ------------------------------------------------------------------
    # Request Lifecycle & Helpers
    # ------------------------------------------------------------------

    def get_db():
        if "db" not in g:
            g.db = get_connection(db_path)
        return g.db

    @app.teardown_appcontext
    def close_db(_exc: Any) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def ensure_csrf_token() -> str:
        token = session.get("csrf_token")
        if not token:
            token = secrets.token_hex(24)
            session["csrf_token"] = token
        return token

    def verify_csrf() -> bool:
        if app.config.get("TESTING") and not app.config.get("ENFORCE_CSRF_IN_TESTS"):
            return True
        expected = session.get("csrf_token", "")
        supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
        return bool(expected and supplied and secrets.compare_digest(expected, supplied))

    @app.before_request
    def load_current_user() -> None:
        user_id = session.get("user_id")
        g.user = None
        g.settings = {
            "button_size": "large",
            "text_size": "medium",
            "theme": "light",
            "speech_rate": 0.9,
            "speech_lang": "en-US",
            "speech_voice": "",
            "interaction_mode": "standard",
        }
        if user_id:
            db = get_db()
            user = models.get_user_by_id(db, int(user_id))
            if user:
                g.user = user
                g.settings = models.get_accessibility_settings(db, int(user_id))
            else:
                session.clear()

    @app.after_request
    def apply_security_headers(resp: Response) -> Response:
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return resp

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        active_sos_count = 0
        if g.user and g.user["role"] == "caregiver":
            try:
                db = get_db()
                row = db.execute(
                    """
                    SELECT COUNT(DISTINCT a.alert_id) AS cnt
                    FROM emergency_recipients r
                    JOIN emergency_alerts a ON a.alert_id = r.alert_id
                    JOIN caregiver_connections cc
                      ON cc.patient_id = a.patient_id AND cc.caregiver_id = r.caregiver_id
                    WHERE r.caregiver_id = ?
                      AND cc.status = 'approved'
                      AND a.status IN ('pending', 'delivered', 'unresolved')
                      AND a.acknowledged_at IS NULL
                    """,
                    (int(g.user["id"]),),
                ).fetchone()
                active_sos_count = int(row["cnt"]) if row else 0
            except Exception:
                active_sos_count = 0
        return {
            "current_user": g.user,
            "user_settings": g.settings,
            "csrf_token": ensure_csrf_token(),
            "languages": LANGUAGES,
            "symbol_icons": models.ALLOWED_SYMBOL_ICONS,
            "active_sos_count": active_sos_count,
            "sos_emergency_types": sos_service.EMERGENCY_TYPES,
        }

    def login_required(role: Optional[str] = None) -> Callable:
        def decorator(fn: Callable) -> Callable:
            @wraps(fn)
            def wrapper(*args: Any, **kwargs: Any):
                if not g.user:
                    if request.path.startswith("/api/"):
                        return jsonify({"error": "Authentication required."}), 401
                    flash("Please sign in to access this page.", "warning")
                    next_role = role or "patient"
                    return redirect(url_for("login", role=next_role, next=request.path))
                if role and g.user["role"] != role:
                    if request.path.startswith("/api/"):
                        return jsonify({"error": "You do not have permission for this action."}), 403
                    flash("That page is only available for a different account role.", "warning")
                    target = "patient_dashboard" if g.user["role"] == "patient" else "caregiver_dashboard"
                    return redirect(url_for(target))
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    def resolve_patient_target(
        conn, requested_patient_id: Optional[int], permission: Optional[str] = None
    ) -> tuple[Optional[int], Optional[dict[str, Any]], bool]:
        """Resolve which patient's data the current user may view/edit.

        Returns (patient_id, patient_user_dict, is_caregiver_mode).
        Enforces strict backend RBAC for caregivers.
        """
        if not g.user:
            return None, None, False
        if g.user["role"] == "patient":
            return int(g.user["id"]), g.user, False
        if requested_patient_id is None:
            return None, None, True
        if not models.is_approved_caregiver(conn, int(g.user["id"]), int(requested_patient_id), permission):
            return None, None, True
        patient = models.get_user_by_id(conn, int(requested_patient_id))
        return (int(requested_patient_id), patient, True) if patient else (None, None, True)

    def save_uploaded_image(file_storage) -> str:
        if not file_storage or not file_storage.filename:
            return ""
        filename = secure_filename(file_storage.filename)
        if "." not in filename:
            raise ValueError("Uploaded image must have a valid file extension (png, jpg, jpeg, webp, gif).")
        ext = filename.rsplit(".", 1)[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise ValueError("Only PNG, JPG, JPEG, WEBP, or GIF images are allowed.")
        unique_name = f"sym_{secrets.token_hex(8)}.{ext}"
        target = Path(app.config["UPLOAD_FOLDER"]) / unique_name
        file_storage.save(target)
        return f"/static/uploads/{unique_name}"

    def is_safe_next_url(target: str) -> bool:
        return bool(target and target.startswith("/") and not target.startswith("//"))

    # ------------------------------------------------------------------
    # PWA / Service Worker Routes
    # ------------------------------------------------------------------

    @app.route("/service-worker.js")
    def service_worker():
        resp = send_from_directory(BASE_DIR / "static", "service-worker.js", mimetype="application/javascript")
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.route("/manifest.json")
    def manifest():
        return send_from_directory(BASE_DIR / "static", "manifest.json", mimetype="application/manifest+json")

    @app.route("/offline")
    def offline_page():
        return render_template("offline.html")

    # ------------------------------------------------------------------
    # Public & Auth Pages
    # ------------------------------------------------------------------

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/login", methods=["GET", "POST"])
    @app.route("/login/<role>", methods=["GET", "POST"])
    def login(role: Optional[str] = None):
        role = role or request.args.get("role") or "patient"
        if role not in ("patient", "caregiver"):
            role = "patient"
        if g.user and request.method == "GET":
            return redirect(url_for("patient_dashboard" if g.user["role"] == "patient" else "caregiver_dashboard"))

        if request.method == "POST":
            if not verify_csrf():
                flash("Security verification failed. Please try signing in again.", "error")
                return render_template("login.html", role=role), 400
            selected_role = request.form.get("role", role)
            if selected_role not in ("patient", "caregiver"):
                selected_role = "patient"
            email = request.form.get("email", "")
            password = request.form.get("password", "")
            db = get_db()
            user = models.authenticate_user(db, email, password, expected_role=selected_role)
            if not user:
                # Provide helpful, clear error feedback without leaking sensitive details
                clean_email = models.normalize_email(email)
                existing = db.execute("SELECT role FROM users WHERE email = ?", (clean_email,)).fetchone()
                if not existing:
                    msg = "No account found with that email address. Please check your email or create an account."
                elif existing["role"] != selected_role:
                    other = existing["role"].title()
                    msg = f"This email is registered as a {other} account. Please switch to the {other} Sign In tab."
                else:
                    msg = "Incorrect password. Please check your password and try again."
                flash(msg, "error")
                return render_template("login.html", role=selected_role, email=email), 401

            session.clear()
            session["user_id"] = int(user["id"])
            session["role"] = user["role"]
            ensure_csrf_token()
            flash(f"Welcome back, {user['full_name']}.", "success")
            next_url = request.args.get("next", "")
            if is_safe_next_url(next_url):
                return redirect(next_url)
            return redirect(url_for("patient_dashboard" if user["role"] == "patient" else "caregiver_dashboard"))

        return render_template("login.html", role=role)

    @app.route("/register", methods=["GET", "POST"])
    @app.route("/register/<role>", methods=["GET", "POST"])
    def register(role: Optional[str] = None):
        role = role or request.args.get("role") or "patient"
        if role not in ("patient", "caregiver"):
            role = "patient"
        if request.method == "POST":
            if not verify_csrf():
                flash("Security verification failed. Please submit the form again.", "error")
                return render_template("register.html", role=role), 400
            selected_role = request.form.get("role", role)
            if selected_role not in ("patient", "caregiver"):
                selected_role = "patient"
            full_name = request.form.get("full_name", "")
            email = request.form.get("email", "")
            password = request.form.get("password", "")
            confirm = request.form.get("confirm_password", "")
            pref_lang = request.form.get("preferred_language", "en-US")

            if password != confirm:
                flash("Passwords do not match. Please try again.", "error")
                return render_template("register.html", role=selected_role, full_name=full_name, email=email), 400

            db = get_db()
            try:
                user = models.create_user(db, full_name, email, password, selected_role, pref_lang)
            except ValueError as exc:
                flash(str(exc), "error")
                return render_template("register.html", role=selected_role, full_name=full_name, email=email), 400

            session.clear()
            session["user_id"] = int(user["id"])
            session["role"] = user["role"]
            ensure_csrf_token()
            flash("Your SayWell account is ready.", "success")
            return redirect(url_for("patient_dashboard" if user["role"] == "patient" else "caregiver_dashboard"))

        return render_template("register.html", role=role)

    @app.route("/logout", methods=["POST", "GET"])
    def logout():
        session.clear()
        flash("You have signed out safely.", "info")
        return redirect(url_for("index"))

    # ------------------------------------------------------------------
    # Patient & Core Communication Pages
    # ------------------------------------------------------------------

    @app.route("/patient/dashboard")
    @login_required("patient")
    def patient_dashboard():
        db = get_db()
        pid = int(g.user["id"])
        profile = models.get_patient_profile(db, pid)
        categories = models.list_categories(db, pid)
        vocab = models.list_vocabulary(db, pid)
        favourites = models.list_saved_phrases(db, pid, favourites_only=True)[:6]
        quick_symbols = [v for v in vocab if v["is_favourite"]][:8]
        connections = models.list_patient_connections(db, pid)
        pending_count = sum(1 for c in connections if c["status"] == "pending")
        approved_count = sum(1 for c in connections if c["status"] == "approved")
        shared_msgs = models.list_shared_messages(db, pid, limit=5)
        recent_alerts = sos_service.list_patient_alerts(db, pid, limit=3)
        emg_contacts = sos_service.list_emergency_contacts(db, pid)
        return render_template(
            "patient_dashboard.html",
            profile=profile,
            categories=categories,
            quick_symbols=quick_symbols,
            favourites=favourites,
            pending_count=pending_count,
            approved_count=approved_count,
            shared_msgs=shared_msgs,
            recent_alerts=recent_alerts,
            emg_contacts_count=len(emg_contacts),
        )

    @app.route("/board")
    def communication_board():
        """Open to signed-in patients immediately; guests can also preview core offline symbols."""
        db = get_db()
        pid = int(g.user["id"]) if g.user and g.user["role"] == "patient" else None
        categories = models.list_categories(db, pid)
        vocab = models.list_vocabulary(db, pid)
        favourites = models.list_saved_phrases(db, pid, favourites_only=True)[:8] if pid else []
        active_cat = request.args.get("category", "all")
        return render_template(
            "communication_board.html",
            categories=categories,
            vocabulary=vocab,
            favourites=favourites,
            active_cat=active_cat,
            is_patient=pid is not None,
        )

    @app.route("/vocabulary", methods=["GET", "POST"])
    @login_required()
    def vocabulary():
        db = get_db()
        requested_pid = request.args.get("patient_id", type=int) or request.form.get("patient_id", type=int)
        pid, target_patient, is_caregiver_mode = resolve_patient_target(db, requested_pid, "can_manage_vocab")

        approved_patients = []
        if g.user["role"] == "caregiver":
            approved_patients = [
                c for c in models.list_caregiver_connections(db, int(g.user["id"]))
                if c["status"] == "approved" and c["can_manage_vocab"]
            ]
            if pid is None and approved_patients and requested_pid is None:
                pid = int(approved_patients[0]["patient_id"])
                target_patient = models.get_user_by_id(db, pid)
            elif requested_pid is not None and pid is None:
                flash("You do not have approved permission to manage vocabulary for that patient.", "error")
                return redirect(url_for("caregiver_dashboard"))

        if request.method == "POST":
            if not verify_csrf():
                flash("Security verification failed. Please retry.", "error")
                return redirect(url_for("vocabulary", patient_id=pid if is_caregiver_mode else None))
            if pid is None:
                flash("Select an approved patient with vocabulary permission first.", "error")
                return redirect(url_for("caregiver_dashboard"))

            action = request.form.get("action", "")
            try:
                if action == "add_category":
                    models.create_category(
                        db,
                        pid,
                        request.form.get("name", ""),
                        request.form.get("icon", "chat"),
                        request.form.get("color", "#1d7d7a"),
                    )
                    flash("New communication category added.", "success")
                elif action == "delete_category":
                    models.delete_category(db, pid, int(request.form.get("category_id", 0)))
                    flash("Custom category removed.", "info")
                elif action == "add_vocab":
                    image_path = save_uploaded_image(request.files.get("image"))
                    models.create_vocabulary_item(
                        db,
                        pid,
                        int(g.user["id"]),
                        int(request.form.get("category_id", 0)),
                        request.form.get("label", ""),
                        request.form.get("spoken_text", ""),
                        request.form.get("symbol_icon", "chat"),
                        image_path=image_path,
                        is_favourite=bool(request.form.get("is_favourite")),
                        is_emergency=bool(request.form.get("is_emergency")),
                    )
                    flash("Custom word or symbol added to the board.", "success")
                elif action == "edit_vocab":
                    uploaded = save_uploaded_image(request.files.get("image"))
                    models.update_vocabulary_item(
                        db,
                        pid,
                        int(request.form.get("vocab_id", 0)),
                        int(request.form.get("category_id", 0)),
                        request.form.get("label", ""),
                        request.form.get("spoken_text", ""),
                        request.form.get("symbol_icon", "chat"),
                        image_path=uploaded if uploaded else None,
                        is_favourite=bool(request.form.get("is_favourite")),
                        is_emergency=bool(request.form.get("is_emergency")),
                    )
                    flash("Vocabulary item updated.", "success")
                elif action == "delete_vocab":
                    models.delete_vocabulary_item(db, pid, int(request.form.get("vocab_id", 0)))
                    flash("Custom vocabulary item deleted.", "info")
            except ValueError as exc:
                flash(str(exc), "error")

            return redirect(url_for("vocabulary", patient_id=pid if is_caregiver_mode else None))

        categories = models.list_categories(db, pid) if pid is not None else []
        vocab_items = models.list_vocabulary(db, pid) if pid is not None else []
        custom_vocab = [v for v in vocab_items if v["is_custom"]]
        custom_cats = [c for c in categories if c["owner_id"] is not None]
        return render_template(
            "vocabulary.html",
            categories=categories,
            custom_categories=custom_cats,
            custom_vocab=custom_vocab,
            all_vocab_count=len(vocab_items),
            target_patient=target_patient,
            is_caregiver_mode=is_caregiver_mode,
            approved_patients=approved_patients,
        )

    @app.route("/pain-map")
    def pain_map():
        db = get_db()
        pid = int(g.user["id"]) if g.user and g.user["role"] == "patient" else None
        recent_reports = models.list_pain_reports(db, pid, limit=6) if pid else []
        return render_template(
            "pain_map.html",
            pain_areas=models.PAIN_AREAS,
            pain_levels=models.PAIN_LEVELS,
            recent_reports=recent_reports,
            is_patient=pid is not None,
        )

    @app.route("/phrases", methods=["GET", "POST"])
    @login_required("patient")
    def phrases():
        db = get_db()
        pid = int(g.user["id"])
        if request.method == "POST":
            if not verify_csrf():
                flash("Security verification failed. Please retry.", "error")
                return redirect(url_for("phrases"))
            action = request.form.get("action", "")
            try:
                if action == "add":
                    models.create_saved_phrase(
                        db,
                        pid,
                        pid,
                        request.form.get("phrase_text", ""),
                        request.form.get("label", ""),
                        request.form.get("category_label", "Personal"),
                        is_favourite=bool(request.form.get("is_favourite")),
                        is_shared=bool(request.form.get("is_shared")),
                        source="custom",
                    )
                    flash("Phrase saved.", "success")
                elif action == "edit":
                    models.update_saved_phrase(
                        db,
                        pid,
                        int(request.form.get("phrase_id", 0)),
                        label=request.form.get("label", ""),
                        phrase_text=request.form.get("phrase_text", ""),
                        category_label=request.form.get("category_label", "Personal"),
                        is_favourite=bool(request.form.get("is_favourite")),
                        is_shared=bool(request.form.get("is_shared")),
                    )
                    flash("Phrase updated.", "success")
                elif action == "toggle_fav":
                    phrase_id = int(request.form.get("phrase_id", 0))
                    new_val = request.form.get("value") == "1"
                    models.update_saved_phrase(db, pid, phrase_id, is_favourite=new_val)
                    flash("Favourite updated.", "info")
                elif action == "toggle_share":
                    phrase_id = int(request.form.get("phrase_id", 0))
                    new_val = request.form.get("value") == "1"
                    models.update_saved_phrase(db, pid, phrase_id, is_shared=new_val)
                    flash("Caregiver sharing updated.", "info")
                elif action == "delete":
                    models.delete_saved_phrase(db, pid, int(request.form.get("phrase_id", 0)))
                    flash("Phrase removed.", "info")
            except ValueError as exc:
                flash(str(exc), "error")
            return redirect(url_for("phrases"))

        all_phrases = models.list_saved_phrases(db, pid)
        cat_rows = models.list_categories(db, pid)
        category_names = ["Personal"] + [c["name"] for c in cat_rows if c["name"] != "Personal"]
        for p in all_phrases:
            if p["category_label"] and p["category_label"] not in category_names:
                category_names.append(p["category_label"])
        used_categories = sorted({p["category_label"] or "Personal" for p in all_phrases})
        return render_template(
            "phrases.html",
            phrases=all_phrases,
            category_names=category_names,
            used_categories=used_categories,
        )

    @app.route("/settings", methods=["GET", "POST"])
    def settings():
        db = get_db()
        requested_pid = request.args.get("patient_id", type=int) or request.form.get("patient_id", type=int)
        approved_patients = []
        is_caregiver_mode = False
        target_user_id: Optional[int] = None
        target_patient: Optional[dict[str, Any]] = None

        if g.user and g.user["role"] == "caregiver":
            is_caregiver_mode = True
            approved_patients = [
                c for c in models.list_caregiver_connections(db, int(g.user["id"]))
                if c["status"] == "approved" and c["can_manage_settings"]
            ]
            if requested_pid:
                if models.is_approved_caregiver(db, int(g.user["id"]), requested_pid, "can_manage_settings"):
                    target_user_id = requested_pid
                    target_patient = models.get_user_by_id(db, requested_pid)
                else:
                    flash("You do not have permission to edit accessibility settings for that patient.", "error")
                    return redirect(url_for("caregiver_dashboard"))
            else:
                target_user_id = int(g.user["id"])
        elif g.user:
            target_user_id = int(g.user["id"])
            target_patient = g.user

        if request.method == "POST":
            if not g.user:
                flash("Sign in to save settings to your account. Changes still apply in this browser.", "info")
                return redirect(url_for("settings"))
            if not verify_csrf():
                flash("Security verification failed. Please retry.", "error")
                return redirect(url_for("settings"))
            if target_user_id is None:
                flash("No target account selected.", "error")
                return redirect(url_for("settings"))

            updated = models.update_accessibility_settings(
                db,
                target_user_id,
                {
                    "button_size": request.form.get("button_size"),
                    "text_size": request.form.get("text_size"),
                    "theme": request.form.get("theme"),
                    "speech_rate": request.form.get("speech_rate"),
                    "speech_lang": request.form.get("speech_lang"),
                    "speech_voice": request.form.get("speech_voice"),
                    "interaction_mode": request.form.get("interaction_mode"),
                },
            )
            if not is_caregiver_mode or target_user_id == int(g.user["id"]):
                g.settings = updated
            if g.user["role"] == "patient" and "emergency_contact_name" in request.form:
                models.update_patient_profile(
                    db,
                    int(g.user["id"]),
                    request.form.get("emergency_contact_name", ""),
                    request.form.get("emergency_contact_phone", ""),
                    request.form.get("communication_notes", ""),
                )
            flash("Accessibility settings saved.", "success")
            if is_caregiver_mode and requested_pid:
                return redirect(url_for("settings", patient_id=requested_pid))
            return redirect(url_for("settings"))

        active_settings = (
            models.get_accessibility_settings(db, target_user_id)
            if target_user_id is not None
            else g.settings
        )
        profile = (
            models.get_patient_profile(db, int(g.user["id"]))
            if g.user and g.user["role"] == "patient"
            else None
        )
        return render_template(
            "settings.html",
            active_settings=active_settings,
            profile=profile,
            is_caregiver_mode=is_caregiver_mode,
            target_patient=target_patient,
            approved_patients=approved_patients,
        )

    @app.route("/caregivers")
    @login_required()
    def caregivers_alias():
        if g.user["role"] == "caregiver":
            return redirect(url_for("caregiver_dashboard"))
        return redirect(url_for("connections"))

    @app.route("/connections", methods=["GET", "POST"])
    @login_required("patient")
    def connections():
        db = get_db()
        pid = int(g.user["id"])
        if request.method == "POST":
            if not verify_csrf():
                flash("Security verification failed. Please retry.", "error")
                return redirect(url_for("connections"))
            action = request.form.get("action", "")
            try:
                if action == "regenerate_code":
                    models.regenerate_invitation_code(db, pid)
                    flash("A new invitation code has been generated.", "success")
                elif action in ("approve", "reject", "revoke", "update"):
                    conn_id = int(request.form.get("connection_id", 0))
                    models.respond_to_connection(
                        db,
                        pid,
                        conn_id,
                        action,
                        can_manage_vocab=bool(request.form.get("can_manage_vocab")),
                        can_manage_settings=bool(request.form.get("can_manage_settings")),
                        can_view_shared_messages=bool(request.form.get("can_view_shared_messages")),
                    )
                    label_map = {
                        "approve": "Caregiver connection approved with your chosen permissions.",
                        "reject": "Connection request rejected.",
                        "revoke": "Caregiver access has been revoked immediately.",
                        "update": "Caregiver permissions updated.",
                    }
                    flash(label_map[action], "success")
                elif action == "delete_shared":
                    models.delete_shared_message(db, pid, int(request.form.get("message_id", 0)))
                    flash("Shared message removed from caregiver view.", "info")
                elif action == "share_message":
                    models.create_shared_message(db, pid, request.form.get("message_text", ""), "custom")
                    flash("Message explicitly shared with approved caregivers.", "success")
                elif action == "add_contact":
                    cg_val = request.form.get("caregiver_id") or None
                    sos_service.add_emergency_contact(
                        db,
                        pid,
                        pid,
                        "patient",
                        contact_name=request.form.get("contact_name", ""),
                        relationship=request.form.get("relationship", ""),
                        phone=request.form.get("phone", ""),
                        priority_order=int(request.form.get("priority_order", 1) or 1),
                        role_tier=request.form.get("role_tier", ""),
                        caregiver_id=int(cg_val) if cg_val else None,
                        is_authorized=bool(request.form.get("is_authorized")),
                        notify_sms=bool(request.form.get("notify_sms")),
                    )
                    flash("Caregiver contact saved.", "success")
                elif action == "update_contact":
                    cg_val = request.form.get("caregiver_id") or None
                    sos_service.update_emergency_contact(
                        db,
                        pid,
                        pid,
                        "patient",
                        contact_id=int(request.form.get("contact_id", 0)),
                        contact_name=request.form.get("contact_name", ""),
                        relationship=request.form.get("relationship", ""),
                        phone=request.form.get("phone", ""),
                        priority_order=int(request.form.get("priority_order", 1) or 1),
                        role_tier=request.form.get("role_tier", ""),
                        caregiver_id=int(cg_val) if cg_val else None,
                        is_authorized=bool(request.form.get("is_authorized")),
                        notify_sms=bool(request.form.get("notify_sms")),
                    )
                    flash("Caregiver contact updated.", "success")
                elif action == "delete_contact":
                    sos_service.delete_emergency_contact(
                        db, pid, pid, "patient", int(request.form.get("contact_id", 0))
                    )
                    flash("Caregiver contact removed.", "info")
            except (ValueError, PermissionError) as exc:
                flash(str(exc), "error")
            return redirect(url_for("connections"))

        profile = models.get_patient_profile(db, pid)
        conn_list = models.list_patient_connections(db, pid)
        shared_msgs = models.list_shared_messages(db, pid, limit=20)
        contacts = sos_service.list_emergency_contacts(db, pid)
        approved_caregivers = sos_service.list_approved_caregivers_for_patient(db, pid)
        return render_template(
            "connections.html",
            profile=profile,
            connections=conn_list,
            shared_messages=shared_msgs,
            contacts=contacts,
            approved_caregivers=approved_caregivers,
        )

    @app.route("/caregiver/dashboard", methods=["GET", "POST"])
    @login_required("caregiver")
    def caregiver_dashboard():
        db = get_db()
        cid = int(g.user["id"])

        if request.method == "POST":
            if not verify_csrf():
                flash("Security verification failed. Please retry.", "error")
                return redirect(url_for("caregiver_dashboard"))
            code = request.form.get("invitation_code", "")
            note = request.form.get("request_note", "")
            try:
                models.request_connection_by_code(db, cid, code, note)
                flash(
                    "Connection request sent. You will only see patient details after the patient approves.",
                    "success",
                )
            except ValueError as exc:
                flash(str(exc), "error")
            return redirect(url_for("caregiver_dashboard"))

        all_conns = models.list_caregiver_connections(db, cid)
        approved = [c for c in all_conns if c["status"] == "approved"]
        pending_or_other = [c for c in all_conns if c["status"] != "approved"]

        selected_patient_id = request.args.get("patient_id", type=int)
        active_conn = None
        shared_messages: list[dict[str, Any]] = []
        shared_phrases: list[dict[str, Any]] = []
        shared_pain: list[dict[str, Any]] = []
        patient_settings = None

        if selected_patient_id:
            active_conn = next((c for c in approved if int(c["patient_id"]) == selected_patient_id), None)
            if not active_conn:
                flash("Access denied: you are not approved to view that patient.", "error")
                return redirect(url_for("caregiver_dashboard"))
        elif approved:
            active_conn = approved[0]

        if active_conn:
            pid = int(active_conn["patient_id"])
            if active_conn["can_view_shared_messages"]:
                shared_messages = models.list_shared_messages(db, pid, limit=20)
                shared_phrases = models.list_saved_phrases(db, pid, shared_only=True)
                shared_pain = models.list_pain_reports(db, pid, shared_only=True, limit=10)
            if active_conn["can_manage_settings"]:
                patient_settings = models.get_accessibility_settings(db, pid)

        sos_alerts = sos_service.list_caregiver_alerts(db, cid, mark_delivered=True, limit=25)
        notif_config = notifications.get_notification_config_summary()

        return render_template(
            "caregiver_dashboard.html",
            approved_connections=approved,
            other_connections=pending_or_other,
            active_conn=active_conn,
            shared_messages=shared_messages,
            shared_phrases=shared_phrases,
            shared_pain=shared_pain,
            patient_settings=patient_settings,
            sos_alerts=sos_alerts,
            notif_config=notif_config,
        )

    # ------------------------------------------------------------------
    # SayWell SOS: Patient Alert, Emergency Contact Management & APIs
    # ------------------------------------------------------------------

    @app.route("/sos")
    @login_required("patient")
    def sos_page():
        db = get_db()
        pid = int(g.user["id"])
        contacts = sos_service.list_emergency_contacts(db, pid)
        approved_caregivers = sos_service.list_approved_caregivers_for_patient(db, pid)
        alerts = sos_service.list_patient_alerts(db, pid, limit=12)
        timeout_seconds = sos_service.get_patient_sos_timeout(db, pid)
        notif_config = notifications.get_notification_config_summary()
        return render_template(
            "sos.html",
            contacts=contacts,
            approved_caregivers=approved_caregivers,
            alerts=alerts,
            timeout_seconds=timeout_seconds,
            notif_config=notif_config,
        )

    @app.route("/emergency-contacts", methods=["GET", "POST"])
    @login_required()
    def emergency_contacts():
        db = get_db()
        requested_pid = request.args.get("patient_id", type=int) or request.form.get("patient_id", type=int)
        pid, target_patient, is_caregiver_mode = resolve_patient_target(db, requested_pid, "can_manage_settings")

        approved_patients = []
        if g.user["role"] == "caregiver":
            approved_patients = [
                c for c in models.list_caregiver_connections(db, int(g.user["id"]))
                if c["status"] == "approved" and c["can_manage_settings"]
            ]
            if pid is None and approved_patients and requested_pid is None:
                pid = int(approved_patients[0]["patient_id"])
                target_patient = models.get_user_by_id(db, pid)
            elif requested_pid is not None and pid is None:
                flash("You do not have authorised permission to manage emergency contacts for that patient.", "error")
                return redirect(url_for("caregiver_dashboard"))

        if request.method == "POST":
            if not verify_csrf():
                flash("Security verification failed. Please retry.", "error")
                return redirect(url_for("emergency_contacts", patient_id=pid if is_caregiver_mode else None))
            if pid is None:
                flash("No authorised patient account selected.", "error")
                return redirect(url_for("caregiver_dashboard"))

            action = request.form.get("action", "")
            try:
                if action == "add_contact":
                    cg_val = request.form.get("caregiver_id") or None
                    sos_service.add_emergency_contact(
                        db,
                        pid,
                        int(g.user["id"]),
                        g.user["role"],
                        contact_name=request.form.get("contact_name", ""),
                        relationship=request.form.get("relationship", ""),
                        phone=request.form.get("phone", ""),
                        priority_order=int(request.form.get("priority_order", 1) or 1),
                        role_tier=request.form.get("role_tier", ""),
                        caregiver_id=int(cg_val) if cg_val else None,
                        is_authorized=bool(request.form.get("is_authorized")),
                        notify_sms=bool(request.form.get("notify_sms")),
                    )
                    flash("Emergency contact added.", "success")
                elif action == "update_contact":
                    cg_val = request.form.get("caregiver_id") or None
                    sos_service.update_emergency_contact(
                        db,
                        pid,
                        int(g.user["id"]),
                        g.user["role"],
                        contact_id=int(request.form.get("contact_id", 0)),
                        contact_name=request.form.get("contact_name", ""),
                        relationship=request.form.get("relationship", ""),
                        phone=request.form.get("phone", ""),
                        priority_order=int(request.form.get("priority_order", 1) or 1),
                        role_tier=request.form.get("role_tier", ""),
                        caregiver_id=int(cg_val) if cg_val else None,
                        is_authorized=bool(request.form.get("is_authorized")),
                        notify_sms=bool(request.form.get("notify_sms")),
                    )
                    flash("Emergency contact updated.", "success")
                elif action == "delete_contact":
                    sos_service.delete_emergency_contact(
                        db, pid, int(g.user["id"]), g.user["role"], int(request.form.get("contact_id", 0))
                    )
                    flash("Emergency contact removed.", "info")
                elif action == "update_timeout":
                    secs = int(request.form.get("sos_timeout_seconds", 30))
                    sos_service.update_patient_sos_timeout(db, pid, secs)
                    flash(f"Escalation timeout updated to {max(5, min(900, secs))} seconds.", "success")
            except (ValueError, PermissionError) as exc:
                flash(str(exc), "error")

            return redirect(url_for("emergency_contacts", patient_id=pid if is_caregiver_mode else None))

        contacts = sos_service.list_emergency_contacts(db, pid) if pid is not None else []
        approved_caregivers = sos_service.list_approved_caregivers_for_patient(db, pid) if pid is not None else []
        timeout_seconds = sos_service.get_patient_sos_timeout(db, pid) if pid is not None else 30
        audit_entries = sos_service.get_patient_audit_log(db, pid, limit=20) if pid is not None else []
        notif_config = notifications.get_notification_config_summary()
        return render_template(
            "emergency_contacts.html",
            contacts=contacts,
            approved_caregivers=approved_caregivers,
            timeout_seconds=timeout_seconds,
            audit_entries=audit_entries,
            notif_config=notif_config,
            target_patient=target_patient,
            is_caregiver_mode=is_caregiver_mode,
            approved_patients=approved_patients,
        )

    @app.route("/api/sos/config")
    @login_required()
    def api_sos_config():
        return jsonify(notifications.get_notification_config_summary())

    @app.route("/api/sos/alerts", methods=["GET", "POST"])
    @login_required("patient")
    def api_sos_alerts():
        db = get_db()
        pid = int(g.user["id"])
        if request.method == "GET":
            return jsonify({"alerts": sos_service.list_patient_alerts(db, pid, limit=15)})

        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        payload = request.get_json(silent=True) or {}
        try:
            alert, is_dup = sos_service.create_emergency_alert(
                db,
                pid,
                payload.get("emergency_type", ""),
                payload.get("message", ""),
                client_request_id=payload.get("client_request_id"),
            )
            return jsonify({
                "alert": alert,
                "duplicate": is_dup,
                "confirmed": True,
                "emergency_services_contacted": False,
            }), (200 if is_dup else 201)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/sos/alerts/<int:alert_id>")
    @login_required()
    def api_sos_alert_detail(alert_id: int):
        db = get_db()
        sos_service.process_escalations(db)
        alert = sos_service.get_alert_detail(db, alert_id)
        if not alert:
            return jsonify({"error": "Alert not found."}), 404

        if g.user["role"] == "patient":
            if int(alert["patient_id"]) != int(g.user["id"]):
                sos_service.log_audit(
                    db, alert_id, int(g.user["id"]), "patient", "unauthorized_access_blocked",
                    "Patient blocked from viewing another patient's SOS alert.",
                )
                db.commit()
                return jsonify({"error": "Access denied."}), 403
        elif g.user["role"] == "caregiver":
            if not sos_service.can_caregiver_access_alert(db, int(g.user["id"]), alert_id):
                sos_service.log_audit(
                    db, alert_id, int(g.user["id"]), "caregiver", "unauthorized_access_blocked",
                    "Unauthorized caregiver blocked from viewing SOS alert.",
                )
                db.commit()
                return jsonify({"error": "Access denied. You are not an authorised recipient of this alert."}), 403
        return jsonify({"alert": alert})

    @app.route("/api/sos/alerts/<int:alert_id>/cancel", methods=["POST"])
    @login_required("patient")
    def api_sos_cancel(alert_id: int):
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        db = get_db()
        try:
            alert = sos_service.cancel_patient_alert(db, alert_id, int(g.user["id"]))
            return jsonify({"alert": alert})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/sos/caregiver/alerts")
    @login_required("caregiver")
    def api_sos_caregiver_alerts():
        db = get_db()
        alerts = sos_service.list_caregiver_alerts(db, int(g.user["id"]), mark_delivered=True, limit=25)
        unack_count = sum(
            1 for a in alerts
            if a["status"] in ("pending", "delivered", "unresolved") and not a["acknowledged_at"]
        )
        return jsonify({"alerts": alerts, "unacknowledged_count": unack_count})

    @app.route("/api/sos/beep", methods=["POST"])
    @login_required("patient")
    def api_sos_beep():
        """Simple one-tap patient-to-caregiver real-time beep notification."""
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        payload = request.get_json(silent=True) or {}
        db = get_db()
        pid = int(g.user["id"])
        try:
            alert, is_dup = sos_service.create_emergency_alert(
                db,
                pid,
                payload.get("emergency_type", "immediate_help"),
                payload.get("message", "Beep alert"),
                client_request_id=payload.get("client_request_id"),
            )
            cg_ids = [int(r["caregiver_id"]) for r in alert["recipients"] if r.get("caregiver_id")]
            live_streams = sos_service.count_connected_caregiver_streams(cg_ids)
            return jsonify({
                "alert": alert,
                "duplicate": is_dup,
                "notified_count": len(alert["recipients"]),
                "live_caregiver_streams": live_streams,
                "confirmed": True,
            }), (200 if is_dup else 201)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/sos/stream")
    @login_required("caregiver")
    def api_sos_stream():
        """Real-time Server-Sent Events stream delivering instant SOS beeps to caregivers."""
        cid = int(g.user["id"])

        @stream_with_context
        def event_stream():
            q = sos_service.subscribe_caregiver(cid)
            try:
                yield "event: connected\ndata: {\"status\":\"ok\"}\n\n"
                while True:
                    try:
                        msg = q.get(timeout=20)
                        ev = msg.get("event", "sos_beep")
                        data_json = json.dumps(msg.get("data", {}))
                        yield f"event: {ev}\ndata: {data_json}\n\n"
                    except queue.Empty:
                        yield ": keepalive\n\n"
            finally:
                sos_service.unsubscribe_caregiver(cid, q)

        headers = {
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
        return Response(event_stream(), mimetype="text/event-stream", headers=headers)

    @app.route("/api/sos/alerts/<int:alert_id>/acknowledge", methods=["POST"])
    @login_required("caregiver")
    def api_sos_acknowledge(alert_id: int):
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        db = get_db()
        try:
            alert, already_ack = sos_service.acknowledge_alert(db, alert_id, int(g.user["id"]))
            return jsonify({"alert": alert, "already_acknowledged": already_ack})
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/sos/alerts/<int:alert_id>/resolve", methods=["POST"])
    @login_required()
    def api_sos_resolve(alert_id: int):
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        db = get_db()
        try:
            alert = sos_service.resolve_alert(db, alert_id, int(g.user["id"]), g.user["role"])
            return jsonify({"alert": alert})
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 403
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/sos/push-subscribe", methods=["POST"])
    @login_required()
    def api_sos_push_subscribe():
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        payload = request.get_json(silent=True) or {}
        keys = payload.get("keys") or {}
        db = get_db()
        try:
            sos_service.save_push_subscription(
                db,
                int(g.user["id"]),
                payload.get("endpoint", ""),
                str(keys.get("p256dh", "")),
                str(keys.get("auth", "")),
            )
            return jsonify({"saved": True}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/emergency")
    def emergency():
        db = get_db()
        pid = int(g.user["id"]) if g.user and g.user["role"] == "patient" else None
        emergency_items = models.list_vocabulary(db, pid, emergency_only=True)
        profile = models.get_patient_profile(db, pid) if pid else None
        return render_template(
            "emergency.html",
            emergency_items=emergency_items,
            profile=profile,
            is_patient=pid is not None,
        )

    @app.route("/testing")
    def testing():
        return render_template("testing.html", test_cases=TESTING_TEMPLATE_ROWS)

    @app.route("/testing/export-csv")
    def export_testing_csv():
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Test Case", "Expected Result", "Actual Result", "Status", "Feedback"])
        for row in TESTING_TEMPLATE_ROWS:
            writer.writerow(row)
        resp = Response(output.getvalue(), mimetype="text/csv")
        resp.headers["Content-Disposition"] = "attachment; filename=saywell_testing_report_template.csv"
        return resp

    # ------------------------------------------------------------------
    # JSON API Endpoints (for JS, Pain Map, Board, Offline Sync)
    # ------------------------------------------------------------------

    @app.route("/api/offline-bundle")
    def api_offline_bundle():
        db = get_db()
        pid = int(g.user["id"]) if g.user and g.user["role"] == "patient" else None
        return jsonify(models.build_offline_bundle(db, pid))

    @app.route("/api/vocabulary")
    def api_vocabulary():
        db = get_db()
        requested_pid = request.args.get("patient_id", type=int)
        if g.user and g.user["role"] == "caregiver" and requested_pid:
            if not models.is_approved_caregiver(db, int(g.user["id"]), requested_pid, "can_manage_vocab"):
                return jsonify({"error": "Not authorized for this patient."}), 403
            pid = requested_pid
        elif g.user and g.user["role"] == "patient":
            pid = int(g.user["id"])
        else:
            pid = None
        category = request.args.get("category")
        return jsonify({
            "categories": models.list_categories(db, pid),
            "vocabulary": models.list_vocabulary(db, pid, category_slug=category or None),
        })

    @app.route("/api/phrases", methods=["POST"])
    @login_required("patient")
    def api_add_phrase():
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        payload = request.get_json(silent=True) or {}
        db = get_db()
        try:
            phrase = models.create_saved_phrase(
                db,
                int(g.user["id"]),
                int(g.user["id"]),
                payload.get("phrase_text", ""),
                payload.get("label", ""),
                payload.get("category_label", "Board"),
                is_favourite=bool(payload.get("is_favourite", True)),
                is_shared=bool(payload.get("is_shared", False)),
                source=payload.get("source", "board"),
            )
            return jsonify({"phrase": phrase}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/share-message", methods=["POST"])
    @login_required("patient")
    def api_share_message():
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        payload = request.get_json(silent=True) or {}
        db = get_db()
        try:
            msg = models.create_shared_message(
                db,
                int(g.user["id"]),
                payload.get("message_text", ""),
                payload.get("message_type", "board"),
            )
            return jsonify({"shared_message": msg}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/pain-report", methods=["POST"])
    def api_pain_report():
        payload = request.get_json(silent=True) or {}
        body_area = payload.get("body_area", "")
        pain_level = payload.get("pain_level", 3)
        sensation = payload.get("sensation", "none")
        share = bool(payload.get("share_with_caregiver", False))
        save_report = bool(payload.get("save_report", True))

        # Guests can generate the sentence locally without storing anything
        if not g.user or g.user["role"] != "patient" or not save_report:
            try:
                level_int = int(pain_level)
                if body_area.lower() not in models.PAIN_AREAS:
                    raise ValueError("Please select a valid body area.")
                if level_int not in models.PAIN_LEVELS:
                    raise ValueError("Pain level must be between 1 and 5.")
                sentence = models.build_pain_sentence(body_area, level_int, sensation)
                return jsonify({"generated_message": sentence, "saved": False})
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        db = get_db()
        try:
            report = models.create_pain_report(
                db, int(g.user["id"]), body_area, int(pain_level), sensation, share_with_caregiver=share
            )
            return jsonify({"report": report, "generated_message": report["generated_message"], "saved": True}), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.route("/api/settings", methods=["GET", "POST"])
    def api_settings():
        if not g.user:
            if request.method == "GET":
                return jsonify({"settings": g.settings, "authenticated": False})
            return jsonify({"settings": request.get_json(silent=True) or g.settings, "authenticated": False})
        db = get_db()
        if request.method == "GET":
            return jsonify({"settings": models.get_accessibility_settings(db, int(g.user["id"])), "authenticated": True})
        if not verify_csrf():
            return jsonify({"error": "Invalid security token."}), 400
        payload = request.get_json(silent=True) or {}
        updated = models.update_accessibility_settings(db, int(g.user["id"]), payload)
        return jsonify({"settings": updated, "authenticated": True})

    @app.route("/api/caregiver/patient/<int:patient_id>/shared")
    @login_required("caregiver")
    def api_caregiver_shared(patient_id: int):
        """Strict RBAC JSON endpoint: only approved caregivers with permission can fetch shared items."""
        db = get_db()
        if not models.is_approved_caregiver(db, int(g.user["id"]), patient_id, "can_view_shared_messages"):
            return jsonify({"error": "Access denied. Patient approval required."}), 403
        return jsonify({
            "shared_messages": models.list_shared_messages(db, patient_id),
            "shared_phrases": models.list_saved_phrases(db, patient_id, shared_only=True),
            "shared_pain_reports": models.list_pain_reports(db, patient_id, shared_only=True),
        })

    # ------------------------------------------------------------------
    # Error Handlers
    # ------------------------------------------------------------------

    @app.errorhandler(403)
    def forbidden(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Access denied."}), 403
        return render_template("error.html", code=403, title="Access Not Permitted",
                               message="You do not have permission to view this information."), 403

    @app.errorhandler(404)
    def not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not found."}), 404
        return render_template("error.html", code=404, title="Page Not Found",
                               message="We could not find the page you were looking for."), 404

    @app.errorhandler(413)
    def too_large(_err):
        flash("The uploaded image is too large. Please choose a file under 3 MB.", "error")
        return redirect(request.referrer or url_for("vocabulary"))

    return app


app = create_app()

if __name__ == "__main__":
    host = os.environ.get("SAYWELL_HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 5000))
    app.run(host=host, port=port, debug=True, threaded=True)
