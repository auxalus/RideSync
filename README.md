# RideSync — Campus Student Ride-Sharing & Pooling Platform

RideSync is a full-stack college student ride-sharing and pooling platform built for **MES IMCC, Pune** (Savitribai Phule Pune University). It connects verified students commuting along similar routes so they can share pillion seats, split fuel expenses with Rapido-style fare estimates, tip hosts, track live two-way GPS distance with smooth map animation, and stay safe with boarding PINs, Emergency SOS, and role-based campus moderation.

---

## 📋 Table of Contents

1. [Application Architecture](#-application-architecture)
2. [Screenshots](#-screenshots)
3. [Frameworks, Tools, Data & External Services](#-frameworks-tools-data--external-services)
4. [Repositories & Open-Source Dependencies](#-repositories--open-source-dependencies)
5. [First-Time Setup on a New Machine](#-first-time-setup-on-a-new-machine)
6. [Commands to Run the Project](#-commands-to-run-the-project)
7. [Cloudflare Tunnel Setup (Without Breaking Django)](#-cloudflare-tunnel-setup-without-breaking-django)
8. [Running Tests & Quality Checks](#-running-tests--quality-checks)
9. [Diagnosing Common Issues](#-diagnosing-common-issues)
10. [Project Information](#-project-information)

---

## 🎯 Application Architecture

- **Student App (Dual-Mode Dashboard):** One shared sidebar/navigation system containing both **Passenger Mode** and **Host Mode**.
  - **7 Student Pages:** Unified Login/Registration & OTP Forgot Password, Home Dashboard, Explore Rides, My Commutes, My Garage, Wallet & Campus Pass, and My Profile (with **College ID front & back upload**).
- **Admin Console (`/admin-panel/`):** Separate staff-only (`is_staff=True`) interface with **6 Management Sections**, each supporting **Search (including `#ID` lookup), Filter, and Sort**:
  1. **Overview** (metrics, moderation queues, recent transactions)
  2. **Current Users** (complete student directory + full-info modal + Suspend/Restore)
  3. **Student Verification** (front & back College ID review, Verify, Reject/Revoke with reason, Request Resubmit)
  4. **Vehicle Verification** (RC, DL, helmet review + rejection comments)
  5. **Ride Management** (live pool monitoring, cancellation badges, Refresh button, host name & `#ride_id` search)
  6. **Complaints & Transactions** (safety/fare reports + wallet ledger)
- **Superadmin Gateway Console (`/superadmin/`):** Isolated `is_superuser=True` screen for configuring **Baileys WhatsApp QR pairing** and **Gmail SMTP** (encrypted App Password) with live test message sending.
- **Native Modals (`<dialog>` & Popover API):** Host/Edit Ride, Booking Confirmation (with Rapido-style fare & optional host tipping), Rider/Host Live Location & Distance Map, Boarding PIN, Cancel Confirmation, Rate Ride, Report Complaint, Emergency SOS, Reject/Revoke Reason dialogs, and Full User Info modal.

---

## 📸 Screenshots

### Student App
| Login & Registration | Home Dashboard |
|---|---|
| ![Login & Registration](docs/screenshots/01_login_register.png) | ![Home Dashboard](docs/screenshots/02_student_dashboard.png) |

| Explore Rides | My Commutes |
|---|---|
| ![Explore Rides](docs/screenshots/03_explore_rides.png) | ![My Commutes](docs/screenshots/04_my_commutes.png) |

| My Garage | Wallet & Campus Pass |
|---|---|
| ![My Garage](docs/screenshots/05_my_garage.png) | ![Wallet & Campus Pass](docs/screenshots/06_wallet_campus_pass.png) |

| My Profile & College ID Verification |
|---|
| ![My Profile & College ID Verification](docs/screenshots/07_my_profile_id_verification.png) |

### Admin Console
| Overview | Current Users Directory |
|---|---|
| ![Admin Overview](docs/screenshots/08_admin_overview.png) | ![Admin Current Users](docs/screenshots/09_admin_current_users.png) |

| Student Verification | Ride Management |
|---|---|
| ![Admin Student Verification](docs/screenshots/10_admin_student_verification.png) | ![Admin Ride Management](docs/screenshots/11_admin_ride_management.png) |

---

## 🛠️ Frameworks, Tools, Data & External Services

### Frameworks & Libraries
| Layer | Technology | Version / Purpose |
|---|---|---|
| Backend Framework | **Python & Django** | Python 3.12+ / `Django>=6.1,<7.0` — views, ORM, auth, CSRF, migrations |
| Database Driver | **PyMySQL** | `PyMySQL>=1.1.0` — MySQL 8 connection |
| Security & Secrets | **cryptography** | `cryptography>=44.0.0` — encrypting Gmail SMTP App Passwords at rest |
| Image Handling | **Pillow** | `Pillow>=11.0.0` — image/upload support |
| Env Config | **python-dotenv** | `python-dotenv>=1.0.0` — loads `.env` settings |
| Frontend Styling | **HTML5 & Tailwind CSS** | CDN Tailwind with custom design tokens (`static/js/tailwind-config.js`) |
| Client JS | **JavaScript (ES Modules)** | Native `<dialog>`, Popover API, Fetch, Geolocation API, `requestAnimationFrame` |
| WhatsApp Gateway | **Node.js & Baileys** | Node 20+, `@whiskeysockets/baileys ^7.3.0`, `pino ^10.4.0`, `qrcode ^1.5.4` |
| Code Quality | **Ruff & Prettier** | Python linting (`ruff check .`) & JS formatting (`prettier 3.10.3`) |

### Used Tools
- **MySQL 8** (`ridesync_db` on `127.0.0.1:3306`)
- **Cloudflare Tunnel (`cloudflared`)** for temporary HTTPS public URLs during mobile/demo testing
- **Mapbox GL JS, Search Box API & Directions API** for corridor maps, autocomplete, driving distance/ETA, and Rapido-style fare previews
- **Git & GitHub** + **GitHub Actions** CI (runs Django tests, Ruff, and gateway checks)
- **Chrome DevTools** for browser verification and mobile responsive testing

### Used Data & Models
RideSync uses a relational MySQL database (`ridesync_db`) seeded locally with realistic **MES IMCC, Pune** sample data (`python manage.py seed_ridesync`):
- **Accounts (`accounts`):** `StudentUser` (profile, College ID front/back, verification status & rejection reason, SOS contact, stats), `OTPVerification` (salted hashed 6-digit OTPs, 5-attempt expiry), `ApiRateLimitBucket`.
- **Rides (`rides`):** `Vehicle` (RC/DL/helmet scans & verification), `RidePool` (route, corridor, seats, fare, solo cab comparison, EV/gender/recurring flags), `RideBooking` (pickup/drop, boarding PIN, `tip_amount`, `rider_lat`/`rider_lng`, `host_lat`/`host_lng`, lifecycle timestamps), `RideFeedback`.
- **Wallet (`wallet`):** `WalletAccount`, `CampusPass`, `WalletTransaction` (internal simulated ledger; live UPI settlement is out of scope).
- **Notifications (`notifications`):** `Notification`, `WhatsAppDelivery` (retryable outbox), `ComplaintReport`, `GmailSMTPConfiguration`, `WhatsAppGatewayConfiguration`.
- **SQL Reference:** Database schema/queries are stored in the project's `.sql` file(s) and Django migrations under each app's `migrations/` folder.

> **Fare Estimate Formula (Rapido-style two-wheeler model):**  
> Base fare `₹20` (first `1.5 km`) + `₹7/km` petrol (`₹5.5/km` EV) after `1.5 km`, compared against a solo cab estimate of `₹40 + (distance_km × ₹14)`. Optional tipping chips: `No tip`, `₹10`, `₹20`, `₹30`, `₹50` (`100%` credited to host, refunded if booking is cancelled).

---

## 📦 Repositories & Open-Source Dependencies

- **RideSync Source Repository:** `https://github.com/auxalus/RideSync`
- **Key Open-Source Libraries:**
  - Django (`https://github.com/django/django`)
  - PyMySQL (`https://github.com/PyMySQL/PyMySQL`)
  - Baileys WhatsApp Web API (`https://github.com/WhiskeySockets/Baileys`)
  - Mapbox GL JS (`https://github.com/mapbox/mapbox-gl-js`)
  - Tailwind CSS (`https://github.com/tailwindlabs/tailwindcss`)
  - Cloudflare `cloudflared` (`https://github.com/cloudflare/cloudflared`)
  - Ruff (`https://github.com/astral-sh/ruff`) & Prettier (`https://github.com/prettier/prettier`)

---

## 💻 First-Time Setup on a New Machine

### 1. Install Prerequisites
- **Python 3.12+** (tested on Python 3.12–3.14)
- **MySQL 8** server running locally on `127.0.0.1:3306`
- **Node.js 20+** and `npm` (for the WhatsApp OTP gateway & JS checks)
- **Cloudflare `cloudflared`** *(optional, only needed for public HTTPS mobile testing)*
  - macOS: `brew install cloudflared`
  - Windows: `winget install --id Cloudflare.cloudflared`
  - Linux: install from Cloudflare's official package repo

### 2. Clone the Repository
```bash
git clone https://github.com/auxalus/RideSync.git
cd RideSync
```

### 3. Create the MySQL Database
```bash
mysql -u root -e "CREATE DATABASE IF NOT EXISTS ridesync_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
```
*(If your MySQL `root` user requires a password, run `mysql -u root -p -e "..."` and set `DB_PASSWORD` in `.env`.)*

### 4. Configure `.env`
```bash
cp .env.example .env
```
Generate secure values for `DJANGO_SECRET_KEY` and `BAILEYS_GATEWAY_TOKEN`:
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```
Key `.env` variables:
- `DJANGO_SECRET_KEY` — 50+ char random string (also encrypts Gmail App Password; keep it stable)
- `DJANGO_DEBUG` — `True` for local dev (`False` in production)
- `DJANGO_ALLOWED_HOSTS` — `localhost,127.0.0.1` *(plus exact Cloudflare tunnel hostname when using a tunnel)*
- `DJANGO_CSRF_TRUSTED_ORIGINS` — exact `https://...` origin(s) *(no trailing slash, no wildcards)*
- `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` — MySQL connection details
- `BAILEYS_GATEWAY_ENABLED=True`, `BAILEYS_GATEWAY_URL=http://127.0.0.1:3100`, `BAILEYS_GATEWAY_TOKEN=<shared-token>`
- `MAPBOX_PUBLIC_TOKEN=<your-mapbox-public-token>` *(optional — enables Mapbox maps, autocomplete, and live route estimates)*

### 5. Set Up Python Virtual Environment & Install Packages
```bash
python3 -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\activate         # Windows PowerShell
pip install -r requirements.lock
pip install -r requirements-dev.txt
```

### 6. Run Database Migrations & Seed Demo Data
```bash
python manage.py migrate
python manage.py seed_ridesync
```

### 7. Install WhatsApp Gateway Dependencies
```bash
cd whatsapp_gateway
npm ci
cd ..
```

### 8. Configure Gmail SMTP & WhatsApp QR (Optional)
1. Start Django and the WhatsApp gateway (see below).
2. Log into `/superadmin/` with a **superuser** account.
3. Under **WhatsApp (Baileys QR)**, scan the QR code to link your sender WhatsApp number and send a test OTP.
4. Under **Email (Gmail SMTP)**, enter your Gmail address and Google **App Password** (requires 2-Step Verification), save, and send a test email.

---

## ▶️ Commands to Run the Project

Open separate terminals for each service (all run locally and bind to loopback):

| Service | Command | Port / URL |
|---|---|---|
| **1. Django Web Server** | `.venv/bin/python manage.py runserver 127.0.0.1:8000` | http://127.0.0.1:8000/login/ |
| **2. Baileys WhatsApp Gateway** *(optional)* | `npm --prefix whatsapp_gateway start` | `http://127.0.0.1:3100` |
| **3. Ride Reminder Worker** *(optional)* | `.venv/bin/python manage.py send_ride_reminders --loop` | Background loop (30-min reminders & WhatsApp outbox) |
| **4. Cloudflare Tunnel** *(optional)* | `cloudflared tunnel --url http://127.0.0.1:8000` | Prints a temporary `https://<random>.trycloudflare.com` URL |

### Demo Accounts (created by `seed_ridesync`)
| Role | Email | Password | Dashboard |
|---|---|---|---|
| **Student 1 (Host & Rider)** | `aarav.mehta@imcc.edu.in` | `ridepool2026` | `/dashboard/` |
| **Student 2 (Rider)** | `neha.joshi@imcc.edu.in` | `ridepool2026` | `/dashboard/` |
| **Campus Admin** | `admin@ridesync.edu.in` | `admin2026` | `/admin-panel/` |

> To promote any user to Admin or Superadmin manually:
> ```bash
> .venv/bin/python manage.py shell -c "from accounts.models import StudentUser; u=StudentUser.objects.get(email='you@imcc.edu.in'); u.is_staff=True; u.is_superuser=True; u.save()"
> ```

---

## 🌐 Cloudflare Tunnel Setup (Without Breaking Django)

Follow these exact steps whenever you start or restart a quick Cloudflare tunnel:

1. **Start Django on loopback first:**
   ```bash
   .venv/bin/python manage.py runserver 127.0.0.1:8000
   ```
2. **Start the tunnel in a second terminal:**
   ```bash
   cloudflared tunnel --url http://127.0.0.1:8000
   ```
3. **Copy the exact generated hostname** from the tunnel output, e.g.:
   `https://example-words-here.trycloudflare.com`
4. **Update `.env` with the exact host and origin** *(do NOT add wildcards like `*.trycloudflare.com` and do NOT leave a trailing `/` on the origin)*:
   ```env
   DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,example-words-here.trycloudflare.com
   DJANGO_CSRF_TRUSTED_ORIGINS=https://example-words-here.trycloudflare.com
   ```
5. **Restart the Django server** so it reloads `.env` (press `Ctrl+C` and re-run `.venv/bin/python manage.py runserver 127.0.0.1:8000`).
6. *(Optional)* If you restrict your `MAPBOX_PUBLIC_TOKEN` by URL in Mapbox Studio, add `https://example-words-here.trycloudflare.com` and remove the old tunnel URL.
7. **Check it works:** Open the tunnel URL in your phone browser (`https://<hostname>/login/`) — log in and submit a form to verify no `DisallowedHost` or `CSRF` error appears.

> **Tip:** To avoid changing the URL at all, restart **only** Django when editing code — leave the `cloudflared` terminal running!

---

## 🧪 Running Tests & Quality Checks

### Full Test Suite
```bash
.venv/bin/python manage.py test
```

### Focused Workflow Tests
```bash
.venv/bin/python manage.py test accounts.test_accounts
.venv/bin/python manage.py test rides.test_rides
.venv/bin/python manage.py test wallet notifications
```

### Static Checks & Formatting
```bash
.venv/bin/python manage.py check          # Django system check
.venv/bin/ruff check .                    # Python linter
node --check static/js/mapbox-maps.js     # JS syntax check
npm --prefix whatsapp_gateway run check   # Node syntax + Prettier check
npm --prefix whatsapp_gateway run format  # Auto-format JS files
```

GitHub Actions automatically runs Django tests, Ruff, and gateway checks on every push and pull request.

---

## 🩺 Diagnosing Common Issues

### 1. `Forbidden (403) — CSRF verification failed` on Cloudflare Tunnel
- **Cause:** `DJANGO_CSRF_TRUSTED_ORIGINS` in `.env` does not match the exact `https://` tunnel URL (or is missing `https://`, has a trailing `/`, or Django wasn't restarted after editing `.env`).
- **Fix:**
  1. Ensure `.env` has `DJANGO_CSRF_TRUSTED_ORIGINS=https://<exact-tunnel-hostname>` (no trailing slash).
  2. Restart `runserver`.
  3. Hard-refresh the browser tab and try submitting again.

### 2. `DisallowedHost at / — Invalid HTTP_HOST header`
- **Cause:** The current Cloudflare tunnel hostname is missing from `DJANGO_ALLOWED_HOSTS`.
- **Fix:** Add `<exact-tunnel-hostname>` (without `https://`) to `DJANGO_ALLOWED_HOSTS` in `.env` and restart Django.

### 3. Cloudflare returns `Error 530` / Tunnel unreachable
- **Cause:** The `cloudflared` process stopped or expired.
- **Fix:** Start a new `cloudflared tunnel --url http://127.0.0.1:8000`, update **both** `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` in `.env` with the new hostname, and restart Django.

### 4. MySQL connection refused or `Unknown database 'ridesync_db'`
- **Cause:** MySQL 8 service is not running, credentials in `.env` are wrong, or the database wasn't created.
- **Fix:** Start MySQL (`brew services start mysql` on macOS), verify `DB_USER` / `DB_PASSWORD` / `DB_PORT` in `.env`, and run `CREATE DATABASE IF NOT EXISTS ridesync_db ...` then `python manage.py migrate`.

### 5. WhatsApp OTP fails / Gateway unauthorized
- **Cause:** `BAILEYS_GATEWAY_TOKEN` is missing or differs between `.env` and the running Node gateway, or WhatsApp QR session logged out.
- **Fix:** Set a matching `BAILEYS_GATEWAY_TOKEN` in `.env`, restart both `npm --prefix whatsapp_gateway start` and Django, then open `/superadmin/` to re-scan the QR code and send a test message.

### 6. Gmail SMTP OTP not sending
- **Cause:** Using your normal Gmail password instead of a **Google App Password**, or `DJANGO_SECRET_KEY` changed after saving the password.
- **Fix:** Enable 2-Step Verification on Google Account, generate a 16-character App Password, re-save it in `/superadmin/`, and click **Send test email**.

### 7. Changes to JS/CSS don't appear on phone
- **Cause:** Browser cached the old static asset.
- **Fix:** Hard refresh the browser tab (or bump the `?v=...` cache-busting query string on the `<script>` tag in `templates/base_app.html`).

### 8. Live GPS shows stale distance or `"Waiting for host GPS"`
- **Cause:** Location permission is blocked on one device, or the host hasn't opened **Check rider location** yet (or desktop browser is using rough Wi-Fi/IP triangulation instead of phone GPS).
- **Fix:** Allow high-accuracy location access on both phones, refresh both tabs once, and keep the ride/modal open — RideSync automatically broadcasts and refreshes GPS every **25 seconds** with smooth route animation.

### 9. Wallet top-up disabled when `DJANGO_DEBUG=False`
- **Cause:** Demo simulated top-ups intentionally fail closed in production mode.
- **Fix:** Keep `DJANGO_DEBUG=True` for local demos, or integrate a verified real payment provider before production deployment.

---

## 🎓 Project Information

- **Project Name:** RideSync — Campus Student Ride-Sharing & Pooling Platform
- **Project Type:** MCA Capstone Team Project
- **Institution:** MES Institute of Management & Career Courses (IMCC), Pune
- **Affiliated University:** Savitribai Phule Pune University
- **Team:** Sujal S. Ghadge (`2601068`) & Yash H. Jaybhaye (`2601084`)
- **Repository:** `https://github.com/auxalus/RideSync`

---

*RideSync — Connecting students, sharing rides, simplifying college commutes.*
