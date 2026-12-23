"""Automated test suite for SayWell SOS Emergency Alert, Alarm & Personal Vocabulary."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import create_app
from database import get_connection
import notifications
import sos_service


class SayWellSosTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_sos.db"
        self.app = create_app({
            "TESTING": True,
            "DB_PATH": str(self.db_path),
            "DISABLE_SOS_SCHEDULER": True,
        })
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

    def _user_id(self, email: str) -> int:
        conn = get_connection(self.db_path)
        try:
            return int(conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()["id"])
        finally:
            conn.close()

    def test_1_both_caregivers_receive_sos_ack_and_resolve(self) -> None:
        self._login("maya.patient@saywell.demo", "SayWellPatient!2026", "patient")
        self.assertEqual(self.client.get("/sos").status_code, 200)
        self.assertEqual(self.client.get("/emergency-contacts").status_code, 200)
        self.assertEqual(self.client.get("/patient/dashboard").status_code, 200)

        resp = self.client.post(
            "/api/sos/alerts",
            json={
                "emergency_type": "pain",
                "message": "Strong pain in my chest right now.",
                "client_request_id": "req-001",
            },
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.get_json()
        self.assertTrue(data["confirmed"])
        self.assertFalse(data["emergency_services_contacted"])
        alert = data["alert"]
        alert_id = alert["alert_id"]
        self.assertEqual(alert["display_status"], "NEW")
        self.assertTrue(alert["is_alarm_active"])
        # BOTH approved caregivers (Arjun & Meera) receive immediately!
        names = [r["recipient_name"] for r in alert["recipients"]]
        self.assertEqual(len(names), 2)
        self.assertTrue(any("Arjun" in n for n in names))
        self.assertTrue(any("Meera" in n for n in names))
        self._logout()

        # Primary caregiver (Arjun) polls dashboard API -> NEW (delivered, NOT resolved!)
        self._login("arjun.caregiver@saywell.demo", "SayWellCare!2026", "caregiver")
        cg_resp = self.client.get("/api/sos/caregiver/alerts")
        self.assertEqual(cg_resp.status_code, 200)
        cg_alerts = cg_resp.get_json()["alerts"]
        self.assertEqual(len(cg_alerts), 1)
        self.assertEqual(cg_alerts[0]["status"], "delivered")
        self.assertEqual(cg_alerts[0]["display_status"], "NEW")
        self.assertTrue(cg_alerts[0]["is_alarm_active"])

        # Acknowledge stops alarm & records Arjun
        ack_resp = self.client.post(f"/api/sos/alerts/{alert_id}/acknowledge", json={})
        self.assertEqual(ack_resp.status_code, 200)
        self.assertFalse(ack_resp.get_json()["already_acknowledged"])
        ack_alert = ack_resp.get_json()["alert"]
        self.assertEqual(ack_alert["display_status"], "ACKNOWLEDGED")
        self.assertFalse(ack_alert["is_alarm_active"])
        self.assertIn("Arjun", ack_alert["acknowledged_by_name"])
        self._logout()

        # Second caregiver (Meera) sees ACKNOWLEDGED (alarm stopped) & duplicate ack ignored
        self._login("meera.caregiver@saywell.demo", "SayWellMeera!2026", "caregiver")
        m_alerts = self.client.get("/api/sos/caregiver/alerts").get_json()["alerts"]
        self.assertEqual(m_alerts[0]["display_status"], "ACKNOWLEDGED")
        self.assertFalse(m_alerts[0]["is_alarm_active"])
        dup_ack = self.client.post(f"/api/sos/alerts/{alert_id}/acknowledge", json={})
        self.assertTrue(dup_ack.get_json()["already_acknowledged"])
        self.assertIn("Arjun", dup_ack.get_json()["alert"]["acknowledged_by_name"])

        # Explicit resolve -> RESOLVED
        res = self.client.post(f"/api/sos/alerts/{alert_id}/resolve", json={})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["alert"]["display_status"], "RESOLVED")

    def test_2_automatic_escalation_to_external_and_unresolved(self) -> None:
        self._login("maya.patient@saywell.demo", "SayWellPatient!2026", "patient")
        # Add an authorised Priority 3 external contact for escalation test
        self.client.post(
            "/emergency-contacts",
            data={
                "action": "add_contact",
                "caregiver_id": "",
                "contact_name": "Neighbour Anita",
                "phone": "+91 98000 00999",
                "priority_order": "3",
                "role_tier": "other",
                "is_authorized": "1",
            },
        )
        resp = self.client.post(
            "/api/sos/alerts",
            json={"emergency_type": "immediate_help", "message": "Need help standing up.", "client_request_id": "esc-001"},
        )
        alert_id = resp.get_json()["alert"]["alert_id"]
        self._logout()

        past_due = (datetime.now(timezone.utc) - timedelta(seconds=10)).strftime("%Y-%m-%d %H:%M:%S")
        conn = get_connection(self.db_path)
        conn.execute(
            "UPDATE emergency_recipients SET escalation_due_at = ? WHERE alert_id = ?",
            (past_due, alert_id),
        )
        conn.commit()
        changed = sos_service.process_escalations(conn)
        detail = sos_service.get_alert_detail(conn, alert_id)
        self.assertEqual(changed, 1)
        self.assertTrue(any(r["recipient_name"] == "Neighbour Anita" for r in detail["recipients"]))
        self.assertIn("escalated", [e["event_type"] for e in detail["audit_log"]])

        # Now expire Priority 3 too -> alert becomes unresolved (never falsely resolved!)
        conn.execute(
            "UPDATE emergency_recipients SET escalation_due_at = ? WHERE alert_id = ?",
            (past_due, alert_id),
        )
        conn.commit()
        changed2 = sos_service.process_escalations(conn)
        detail2 = sos_service.get_alert_detail(conn, alert_id)
        conn.close()
        self.assertEqual(changed2, 1)
        self.assertEqual(detail2["status"], "unresolved")
        self.assertTrue(detail2["is_alarm_active"])
        self.assertIn("marked_unresolved", [e["event_type"] for e in detail2["audit_log"]])

    def test_3_unauthorized_caregiver_blocked_and_audited(self) -> None:
        self._login("maya.patient@saywell.demo", "SayWellPatient!2026", "patient")
        alert_id = self.client.post(
            "/api/sos/alerts",
            json={"emergency_type": "unwell", "message": "Private medical note.", "client_request_id": "auth-001"},
        ).get_json()["alert"]["alert_id"]
        self._logout()

        self._login("lina.caregiver@saywell.demo", "SayWellLina!2026", "caregiver")
        cg_list = self.client.get("/api/sos/caregiver/alerts").get_json()["alerts"]
        self.assertEqual(cg_list, [])
        self.assertEqual(self.client.get(f"/api/sos/alerts/{alert_id}").status_code, 403)
        self.assertEqual(self.client.post(f"/api/sos/alerts/{alert_id}/acknowledge", json={}).status_code, 403)
        self._logout()

        self._login("arjun.caregiver@saywell.demo", "SayWellCare!2026", "caregiver")
        self.assertEqual(
            self.client.post("/api/sos/alerts", json={"emergency_type": "pain"}).status_code,
            403,
        )

    def test_4_duplicate_sos_and_patient_cancel(self) -> None:
        self._login("maya.patient@saywell.demo", "SayWellPatient!2026", "patient")
        r1 = self.client.post(
            "/api/sos/alerts",
            json={"emergency_type": "medical_assistance", "message": "Help", "client_request_id": "dup-xyz"},
        )
        self.assertEqual(r1.status_code, 201)
        id1 = r1.get_json()["alert"]["alert_id"]

        r2 = self.client.post(
            "/api/sos/alerts",
            json={"emergency_type": "medical_assistance", "message": "Help", "client_request_id": "dup-xyz"},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertTrue(r2.get_json()["duplicate"])
        self.assertEqual(r2.get_json()["alert"]["alert_id"], id1)

        rc = self.client.post(f"/api/sos/alerts/{id1}/cancel", json={})
        self.assertEqual(rc.status_code, 200)
        self.assertEqual(rc.get_json()["alert"]["status"], "cancelled")

    def test_5_phrases_crud_caregivers_alias_and_login_errors(self) -> None:
        # Helpful role mismatch login error
        bad_role = self._login("arjun.caregiver@saywell.demo", "SayWellCare!2026", "patient")
        self.assertIn(b"Caregiver Sign In tab", bad_role.data)

        bad_email = self._login("nobody@example.com", "pw1234", "patient")
        self.assertIn(b"No account found", bad_email.data)

        # Patient logs in and tests Phrases add/edit/delete
        self._login("maya.patient@saywell.demo", "SayWellPatient!2026", "patient")
        self.assertEqual(self.client.get("/caregivers", follow_redirects=True).status_code, 200)
        self.assertEqual(self.client.get("/static/audio/emergency-alarm.wav").status_code, 200)

        self.client.post(
            "/phrases",
            data={
                "action": "add",
                "label": "Blanket",
                "category_label": "Comfort",
                "phrase_text": "Could you bring me a warm blanket?",
                "is_favourite": "1",
            },
        )
        conn = get_connection(self.db_path)
        p = conn.execute("SELECT * FROM saved_phrases WHERE label = 'Blanket'").fetchone()
        conn.close()
        self.assertIsNotNone(p)

        self.client.post(
            "/phrases",
            data={
                "action": "edit",
                "phrase_id": p["id"],
                "label": "Warm Blanket",
                "category_label": "Comfort",
                "phrase_text": "Please bring a warm blanket right now.",
                "is_favourite": "1",
            },
        )
        conn = get_connection(self.db_path)
        p2 = conn.execute("SELECT * FROM saved_phrases WHERE id = ?", (p["id"],)).fetchone()
        conn.close()
        self.assertEqual(p2["label"], "Warm Blanket")

        self.client.post("/phrases", data={"action": "delete", "phrase_id": p["id"]})
        conn = get_connection(self.db_path)
        self.assertIsNone(conn.execute("SELECT id FROM saved_phrases WHERE id = ?", (p["id"],)).fetchone())
        conn.close()

        # Caregivers page CRUD (add, edit, remove contact right from /connections)
        self.client.post(
            "/connections",
            data={
                "action": "add_contact",
                "contact_name": "Nurse Kavya",
                "relationship": "Home Nurse",
                "phone": "+91 98000 00777",
                "priority_order": "4",
                "role_tier": "other",
                "is_authorized": "1",
            },
        )
        conn = get_connection(self.db_path)
        ec = conn.execute("SELECT * FROM emergency_contacts WHERE contact_name = 'Nurse Kavya'").fetchone()
        conn.close()
        self.assertIsNotNone(ec)
        self.client.post(
            "/connections",
            data={
                "action": "update_contact",
                "contact_id": ec["contact_id"],
                "contact_name": "Nurse Kavya R",
                "relationship": "Night Nurse",
                "phone": "+91 98000 00778",
                "priority_order": "4",
                "role_tier": "other",
                "is_authorized": "1",
            },
        )
        self.client.post("/connections", data={"action": "delete_contact", "contact_id": ec["contact_id"]})
        conn = get_connection(self.db_path)
        self.assertIsNone(conn.execute("SELECT contact_id FROM emergency_contacts WHERE contact_id = ?", (ec["contact_id"],)).fetchone())
        conn.close()

    def test_6_sms_never_claims_sent_without_provider_config(self) -> None:
        summary = notifications.get_notification_config_summary()
        self.assertFalse(summary["sms_configured"])
        self.assertFalse(summary["emergency_services_auto_contacted"])
        res = notifications.send_sms_notification("+91 98000 00101", "Test SOS")
        self.assertEqual(res["status"], "provider_not_configured")


if __name__ == "__main__":
    unittest.main(verbosity=2)
