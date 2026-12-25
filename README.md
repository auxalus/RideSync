# RideSync

### College Student Ride-Sharing Platform

RideSync is a college-focused ride-sharing platform designed to connect students travelling on similar routes at compatible times. The platform helps students coordinate shared rides, manage bookings, and share travel expenses conveniently.

The project aims to make daily college commuting more affordable, convenient, and efficient by making better use of available seats in private two-wheelers and cars.

## 🎯 Project Objectives

- Connect college students travelling on similar routes across Pune corridors.
- Match students based on pickup locations, destinations, gender preferences, and travel schedules.
- Support recurring rides for regular college schedules.
- Enable students to create, search, join, and manage rides with 4-digit boarding PINs.
- Calculate and share travel expenses among passengers via Split Wallet and Campus Passes.
- Provide student OTP verification, vehicle/helmet checks, ratings, and feedback to improve trust.
- Reduce individual commuting costs, carbon emissions, and unnecessary vehicle usage.

## ✨ Implemented Modules

1. **User Registration & Student Verification** (`accounts`) — College email + mobile 6-digit OTP verification, student sign-in, profile management, and emergency SOS contact.
2. **Commute Pool Finder & Ride Host** (`rides`) — Live Pune Corridor Map, smart route matching, gender-match & EV filters, Ride Host route publishing, and pillion request approvals.
3. **My Commutes & Ratings** (`rides`) — Active boarding pass with 4-digit PIN, scheduled rides, ride history ledger, and post-ride star ratings & feedback.
4. **Helmet & Bike Garage** (`rides`) — Two-wheeler / EV registration, driving license & RC document uploads, ISI helmet checklist, and Campus SOS settings.
5. **Split Wallet & Campus Pass** (`wallet`) — Instant UPI top-ups, automatic split-fare debit/host fuel offset payouts, Weekly Student Bundle pass, and transaction ledger.
6. **Notifications & Admin Management** (`notifications`) — Live notification popover, safety/fare complaint reporting, and Admin Console for student/vehicle verification and report resolution.

## 🛠️ Technology Stack

| Technology | Purpose |
|---|---|
| HTML5 & Tailwind CSS | Web structure and responsive UI |
| JavaScript (ES Modules) | Client interactivity, native `<dialog>` & Popover API |
| Python & Django 6 | Full-stack web framework & ORM |
| MySQL 8 | Relational database (`ridesync_db`) |
| Git & GitHub | Version control and collaboration |

## 🚀 Local Setup & Run Instructions

### 1. Prerequisites
- Python 3.12+
- MySQL 8 server running locally (`127.0.0.1:3306`)

### 2. Configure Database & Environment
```bash
mysql -u root -e "CREATE DATABASE IF NOT EXISTS ridesync_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
cp .env.example .env
# Edit .env if your MySQL root user has a password
```

### 3. Install Dependencies, Migrate & Seed Data
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_ridesync
```

### 4. Run the Development Server
```bash
python manage.py runserver
```
Open http://127.0.0.1:8000/login/ in your browser.

**Demo Student Account (pre-seeded):**
- **Email:** `aarav.mehta@imcc.edu.in`
- **Password:** `ridepool2026`

### 5. Run Automated Tests
```bash
python manage.py test
```

## 🎓 Project Information

- **Project Name:** RideSync
- **Project Type:** MCA Capstone Team Project
- **Institution:** Institute of Management and Career Courses (IMCC), Pune
- **Team Name:** Team Ekta
- **Project Track:** Artificial Intelligence & Machine Learning
- **Project Category:** Capstone Team Project

---

*RideSync — Connecting students, sharing rides, simplifying college commutes.*
