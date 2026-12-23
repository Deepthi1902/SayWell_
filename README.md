# SayWell – Affordable Assistive Communication Tool for Speech Disabilities

SayWell is a full-stack Python (Flask + SQLite) assistive communication web application built to help people with speech or communication difficulties express everyday needs, feelings, and pain independently using symbols, text, and user-controlled Text-to-Speech.

## Key Features

- **Symbol-to-Speech Communication Board** with 10 built-in categories (Food, Water, Feelings, Health, Pain, Help, Family, Daily Activities, Yes / No, Emergency), smart sentence building, custom typing, Remove Last, Clear, Save Favourite, and Share with Caregiver.
- **User-Controlled Browser Text-to-Speech** with Play, Stop, Repeat, speed adjustment, language selection, and voice selection (never auto-speaks without user click).
- **Pain Communication Body Map** (front & back interactive SVG) with 8 body areas, 5 pain levels, sensation choices, and first-person sentence generation. *(Communication only — does not diagnose diseases or suggest treatment.)*
- **Personalised Vocabulary & Categories** with custom photo upload (PNG/JPG/WEBP/GIF, max 3 MB), SVG icon picker, edit/delete, and favourite phrases.
- **Patient-Caregiver Privacy & Approval Workflow** with unique invitation codes, backend RBAC checks, granular permissions, explicit message sharing, and instant revocation.
- **Accessibility Settings** including Small/Medium/Large buttons, S–XL text size, Light/Dark themes, Simple/Standard interaction modes, and speech pacing.
- **Offline Support** via Service Worker caching + LocalStorage sync for core symbols, saved phrases, emergency board, and local Text-to-Speech.
- **Emergency Communication** page with large high-contrast quick-speak buttons.
- **Testing & Evaluation Guide** with downloadable CSV template (no invented results or clinical validation claims).

## Installation & Local Execution

From the `SayWell` directory:

```bash
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

The SQLite database (`data/saywell.db`) is created and seeded automatically on first launch.

## Demonstration Accounts (Prototype Only)

Change all passwords before any real deployment.

| Role | Name | Email | Password | Notes |
| --- | --- | --- | --- | --- |
| Patient | Maya Nair (Demo) | `maya.patient@saywell.demo` | `SayWellPatient!2026` | Code `SW-MAYA-2026`, Primary: Arjun, Secondary: Meera, pending request from Lina |
| Patient | Priya Menon (Demo) | `priya.patient@saywell.demo` | `SayWellPriya!2026` | Code `SW-PRIYA-2026`, unconnected for testing invitation requests |
| Caregiver | Arjun Rao (Demo) | `arjun.caregiver@saywell.demo` | `SayWellCare!2026` | Approved Primary caregiver for Maya (vocab, settings & SOS alerts) |
| Caregiver | Meera Kulkarni (Demo) | `meera.caregiver@saywell.demo` | `SayWellMeera!2026` | Approved Secondary backup caregiver for Maya (receives SOS escalations) |
| Caregiver | Lina Joseph (Demo) | `lina.caregiver@saywell.demo` | `SayWellLina!2026` | Pending request on Maya's Connections page (cannot view private data or SOS alerts) |

## SayWell SOS – Emergency Alert & Notification Configuration

Optional SMS and Web Push settings are read strictly from environment variables (never hardcoded):

```powershell
$env:SAYWELL_SOS_DEFAULT_TIMEOUT = "30"   # Escalation timeout in seconds
$env:SAYWELL_SMS_PROVIDER = "none"        # none | twilio | webhook
# Optional Twilio credentials:
# $env:TWILIO_ACCOUNT_SID = "..."
# $env:TWILIO_AUTH_TOKEN = "..."
# $env:TWILIO_FROM_NUMBER = "..."
# Optional generic SMS webhook:
# $env:SAYWELL_SMS_WEBHOOK_URL = "https://..."
# $env:SAYWELL_SMS_WEBHOOK_TOKEN = "..."
```

> **Important:** SayWell SOS only notifies the patient's authorised SayWell emergency contacts. Local emergency services (112 / 108 / 911) are **never** contacted automatically.

## Running Automated Tests

```bash
python tests/test_saywell.py
python tests/test_sos.py
```

## Two-Device Emergency Alarm Testing Guide

1. Start SayWell on your local Wi-Fi network from Windows PowerShell:
   ```powershell
   cd C:\Users\SHARMILA\.gemini\antigravity\scratch\SayWell
   $env:SAYWELL_HOST = "0.0.0.0"
   python app.py
   ```
2. Find your computer's local IPv4 address using `ipconfig` (e.g., `192.168.1.25`).
3. **Caregiver Device** (phone, tablet, or laptop on the same Wi-Fi):
   - Open `http://<YOUR_IP>:5000/login/caregiver`.
   - Sign in as **Arjun Rao** (`arjun.caregiver@saywell.demo` / `SayWellCare!2026`).
   - Click **ENABLE EMERGENCY SOUND** (unlocks browser audio playback) and verify the bar turns green.
   - Click **TEST ALARM SOUND** to confirm device volume and speakers work.
   - Optionally open another page (e.g. **Vocabulary** or **Settings**) to verify the alarm still detects alerts anywhere in the app.
4. **Patient Device** (second phone/browser/tab):
   - Open `http://<YOUR_IP>:5000/login/patient`.
   - Sign in as **Maya Nair** (`maya.patient@saywell.demo` / `SayWellPatient!2026`).
   - Click the large red **SOS EMERGENCY** button, choose **Pain or discomfort**, add a message, and send.
5. **Observe & Verify**:
   - Within ~3 seconds (no refresh needed), the caregiver device displays the red emergency overlay and plays the **loud repeating emergency alarm** (`static/audio/emergency-alarm.wav`).
   - If you also log in as **Meera Kulkarni** (`meera.caregiver@saywell.demo` / `SayWellMeera!2026`) on a 3rd tab/device, **both** caregivers receive the alert and hear the alarm simultaneously.
   - Click **ACKNOWLEDGE EMERGENCY** on either caregiver device → the alarm stops immediately on **both** devices, status updates to `ACKNOWLEDGED`, and the caregiver can later click **Mark Resolved**.
   - Note: For **background/closed-browser** Web Push notifications on a phone/remote device, deploy behind **HTTPS** with VAPID keys configured via environment variables.
