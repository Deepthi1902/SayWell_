"""Automated verification suite for SayWell backend, SQLite, and RBAC."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import create_app
from database import get_connection
import models


class SayWellTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_saywell.db"
        self.app = create_app({"TESTING": True, "DB_PATH": str(self.db_path)})
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _login(self, email: str, password: str, role: str):
        return self.client.post(
            f"/login/{role}",
            data={"email": email, "password": password, "role": role},
            follow_redirects=True,
        )

    def _logout(self):
        return self.client.post("/logout", follow_redirects=True)

    def test_public_pages_and_pwa_assets(self) -> None:
        for path in [
            "/",
            "/login/patient",
            "/login/caregiver",
            "/register/patient",
            "/register/caregiver",
            "/board",
            "/pain-map",
            "/emergency",
            "/settings",
            "/testing",
            "/testing/export-csv",
            "/offline",
            "/manifest.json",
            "/service-worker.js",
            "/api/offline-bundle",
            "/api/vocabulary",
        ]:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Expected 200 for {path}, got {resp.status_code}")

    def test_passwords_are_hashed_not_plaintext(self) -> None:
        conn = get_connection(self.db_path)
        try:
            row = conn.execute(
                "SELECT password_hash FROM users WHERE email = ?", ("maya.patient@saywell.demo",)
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertNotEqual(row["password_hash"], "SayWellPatient!2026")
            self.assertIn("scrypt", row["password_hash"])
        finally:
            conn.close()

    def test_patient_registration_and_login_flow(self) -> None:
        resp = self.client.post(
            "/register/patient",
            data={
                "role": "patient",
                "full_name": "Test Patient",
                "email": "test.patient@example.com",
                "password": "Password123",
                "confirm_password": "Password123",
                "preferred_language": "en-IN",
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Hello, Test Patient", resp.data)
        self.assertIn(b"SW-", resp.data)

        # Verify all patient pages load
        for path in ["/patient/dashboard", "/board", "/vocabulary", "/pain-map", "/phrases", "/settings", "/connections", "/emergency"]:
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, f"Failed patient page {path}")

        self._logout()
        bad = self._login("test.patient@example.com", "WrongPass", "patient")
        self.assertIn(b"Incorrect password", bad.data)

        good = self._login("test.patient@example.com", "Password123", "patient")
        self.assertIn(b"Hello, Test Patient", good.data)

    def test_rbac_blocks_unapproved_caregiver_and_private_data(self) -> None:
        # Login as demo caregiver Arjun (NOT approved for Priya)
        self._login("arjun.caregiver@saywell.demo", "SayWellCare!2026", "caregiver")

        conn = get_connection(self.db_path)
        priya_id = conn.execute("SELECT id FROM users WHERE email = ?", ("priya.patient@saywell.demo",)).fetchone()["id"]
        maya_id = conn.execute("SELECT id FROM users WHERE email = ?", ("maya.patient@saywell.demo",)).fetchone()["id"]
        conn.close()

        # Unapproved patient API -> 403
        r_denied = self.client.get(f"/api/caregiver/patient/{priya_id}/shared")
        self.assertEqual(r_denied.status_code, 403)

        # Unapproved patient dashboard redirect with error
        r_dash = self.client.get(f"/caregiver/dashboard?patient_id={priya_id}", follow_redirects=True)
        self.assertIn(b"Access denied", r_dash.data)

        # Unapproved patient vocab API -> 403
        r_vocab = self.client.get(f"/api/vocabulary?patient_id={priya_id}")
        self.assertEqual(r_vocab.status_code, 403)

        # Approved patient (Maya) API -> 200, excludes private phrase
        r_maya = self.client.get(f"/api/caregiver/patient/{maya_id}/shared")
        self.assertEqual(r_maya.status_code, 200)
        data = r_maya.get_json()
        phrase_texts = [p["phrase_text"] for p in data["shared_phrases"]]
        self.assertIn("Could I have a glass of warm water, please?", phrase_texts)
        self.assertNotIn("I would like some quiet time to read.", phrase_texts)

    def test_full_connection_approval_and_revoke_workflow(self) -> None:
        # 1. Caregiver sends request to Priya using code SW-PRIYA-2026
        self._login("arjun.caregiver@saywell.demo", "SayWellCare!2026", "caregiver")
        req_resp = self.client.post(
            "/caregiver/dashboard",
            data={"invitation_code": "SW-PRIYA-2026", "request_note": "Morning support"},
            follow_redirects=True,
        )
        self.assertIn(b"Connection request sent", req_resp.data)
        # Name must still be hidden while pending!
        self.assertIn(b"Protected Patient Account", req_resp.data)
        self._logout()

        # 2. Priya sees pending request and approves with vocab permission
        self._login("priya.patient@saywell.demo", "SayWellPriya!2026", "patient")
        conn = get_connection(self.db_path)
        priya_id = conn.execute("SELECT id FROM users WHERE email = ?", ("priya.patient@saywell.demo",)).fetchone()["id"]
        arjun_id = conn.execute("SELECT id FROM users WHERE email = ?", ("arjun.caregiver@saywell.demo",)).fetchone()["id"]
        conn_row = conn.execute(
            "SELECT id FROM caregiver_connections WHERE patient_id = ? AND caregiver_id = ?",
            (priya_id, arjun_id),
        ).fetchone()
        conn.close()

        app_resp = self.client.post(
            "/connections",
            data={
                "connection_id": conn_row["id"],
                "action": "approve",
                "can_view_shared_messages": "1",
                "can_manage_vocab": "1",
            },
            follow_redirects=True,
        )
        self.assertIn(b"approved", app_resp.data.lower())
        self._logout()

        # 3. Arjun can now view Priya's shared endpoint
        self._login("arjun.caregiver@saywell.demo", "SayWellCare!2026", "caregiver")
        self.assertEqual(self.client.get(f"/api/caregiver/patient/{priya_id}/shared").status_code, 200)
        self._logout()

        # 4. Priya revokes access -> immediately blocked again
        self._login("priya.patient@saywell.demo", "SayWellPriya!2026", "patient")
        self.client.post(
            "/connections",
            data={"connection_id": conn_row["id"], "action": "revoke"},
            follow_redirects=True,
        )
        self._logout()

        self._login("arjun.caregiver@saywell.demo", "SayWellCare!2026", "caregiver")
        self.assertEqual(self.client.get(f"/api/caregiver/patient/{priya_id}/shared").status_code, 403)

    def test_pain_map_and_vocabulary_crud_and_settings(self) -> None:
        self._login("maya.patient@saywell.demo", "SayWellPatient!2026", "patient")

        # Pain sentence checks
        r = self.client.post(
            "/api/pain-report",
            json={"body_area": "stomach", "pain_level": 4, "sensation": "sharp", "share_with_caregiver": True},
        )
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["generated_message"], "My stomach hurts a lot, with a sharp feeling.")
        # Plural agreement
        self.assertEqual(models.build_pain_sentence("hands", 2, "throbbing"), "My hands hurt a little, with a throbbing feeling.")
        self.assertEqual(models.build_pain_sentence("head", 1, ""), "My head feels comfortable, with no pain.")

        # Custom category + vocabulary add/edit/delete
        self.client.post("/vocabulary", data={"action": "add_category", "name": "Hobbies", "icon": "music", "color": "#2c8c6f"})
        conn = get_connection(self.db_path)
        cat_id = conn.execute("SELECT id FROM categories WHERE name = 'Hobbies'").fetchone()["id"]
        conn.close()

        self.client.post(
            "/vocabulary",
            data={
                "action": "add_vocab",
                "category_id": cat_id,
                "label": "Chess",
                "spoken_text": "Would you like to play chess?",
                "symbol_icon": "happy",
                "is_favourite": "1",
            },
        )
        conn = get_connection(self.db_path)
        vocab = conn.execute("SELECT * FROM vocabulary WHERE label = 'Chess'").fetchone()
        conn.close()
        self.assertIsNotNone(vocab)

        self.client.post(
            "/vocabulary",
            data={
                "action": "edit_vocab",
                "vocab_id": vocab["id"],
                "category_id": cat_id,
                "label": "Board Game",
                "spoken_text": "Let us play a board game.",
                "symbol_icon": "happy",
            },
        )
        self.client.post("/vocabulary", data={"action": "delete_vocab", "vocab_id": vocab["id"]})
        conn = get_connection(self.db_path)
        self.assertIsNone(conn.execute("SELECT id FROM vocabulary WHERE id = ?", (vocab["id"],)).fetchone())
        conn.close()

        # Accessibility settings persistence
        self.client.post(
            "/settings",
            data={
                "button_size": "large",
                "text_size": "xlarge",
                "theme": "dark",
                "speech_rate": "0.8",
                "speech_lang": "en-IN",
                "speech_voice": "",
                "interaction_mode": "simple",
            },
        )
        r_set = self.client.get("/api/settings")
        s = r_set.get_json()["settings"]
        self.assertEqual(s["theme"], "dark")
        self.assertEqual(s["text_size"], "xlarge")
        self.assertEqual(s["interaction_mode"], "simple")
        self.assertAlmostEqual(s["speech_rate"], 0.8, places=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
