# BloodLine – Smart Blood Donation and Emergency Coordination System

BloodLine is a role-based web application built with **HTML, CSS, JavaScript, Python Flask, and SQLite** to coordinate voluntary blood donors, verified hospitals, licensed blood banks, and system administrators.

> **Clinical & Safety Disclaimer:** BloodLine is a logistics coordination prototype. It does **not** make automated medical eligibility decisions or automated blood compatibility decisions. All clinical screening, testing, and cross-matching must be performed by qualified medical professionals.

---

## Key Features

- **Professional Responsive UI:** White, dark red (`#8B0000`), and light grey palette with responsive top navigation and collapsible dashboard sidebar across laptop and mobile devices.
- **Role-Separated Authentication:** Dedicated registration and login portals for **Donors**, **Hospitals**, **Blood Banks**, and **Administrators**.
- **Account Governance:**
  - Donor accounts activate immediately in the prototype.
  - Hospital and Blood Bank accounts start in `PENDING` status until verified by an Administrator.
  - Public administrator self-registration is blocked unless a valid `BLOODLINE_ADMIN_INVITE_CODE` is provided.
- **Detailed Blood Bank Inventory:** Tracks blood group, blood component, unit quantity, collection date, expiry date, and stock status.
- **Hospital Coordination Tools:** Submit prioritized requests (`routine`, `urgent`, `emergency`, `critical`), search participating blood bank inventory by blood group and city, and view **anonymized preliminary donor suggestions** without exposing private donor PII.
- **In-App Notifications & Audit Trail:** Emergency request alerts, organization verification notices, and security audit logging.

---

## Security Controls

- Salted `scrypt` password hashing via `werkzeug.security` + password strength enforcement.
- Constant-time session CSRF token validation on all state-changing `POST` requests.
- Server-side role-based access control (`@login_required`, `@roles_required`) and strict record ownership checks.
- SQLite parameterized queries (`?` placeholders) with `PRAGMA foreign_keys = ON`.
- Login attempt throttling/lockout, `HttpOnly` + `SameSite=Lax` session cookies, and CSP/frame/content-type security headers.
- Strict donor PII protection: private donor names, emails, and phone numbers are never shown publicly or in preliminary hospital suggestions.

---

## Installation & Running

1. **Create and activate a virtual environment:**

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

2. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

3. **Initialize the SQLite database and seed fictional demo data:**

   ```bash
   flask --app app init-db
   flask --app app seed-db
   ```

4. **Run the development server:**

   ```bash
   flask --app app run --debug
   ```

   Open `http://127.0.0.1:5000` in your browser.

---

## Environment Variables (Optional for Dev, Required for Production)

| Variable | Description | Dev Default |
|---|---|---|
| `BLOODLINE_ENV` | `development`, `testing`, or `production` | `development` |
| `BLOODLINE_SECRET_KEY` | Flask session signing secret (`>= 32` chars, high entropy, required in production) | Dev fallback key |
| `BLOODLINE_ADMIN_INVITE_CODE` | Required invitation code for `/register/admin` (`>= 16` chars in production; if unset in production, `/register/admin` stays disabled) | `BLOODLINE-ADMIN-2026` |
| `BLOODLINE_BOOTSTRAP_ADMIN_EMAIL` | Optional one-time initial administrator email for startup/CLI bootstrap | Unset |
| `BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD` | Optional one-time initial administrator password (must meet complexity rules; never hardcoded) | Unset |
| `BLOODLINE_BOOTSTRAP_ADMIN_NAME` | Optional display name for the bootstrapped administrator | `System Administrator` |
| `BLOODLINE_DB_PATH` | Path to SQLite database file | `instance/bloodline.db` |

---

## Deploying Safely on Render

1. **Create a Render Web Service** connected to your repository with Python 3.
2. **Build Command:**

   ```bash
   pip install -r requirements.txt
   ```

3. **Start Command:**

   ```bash
   gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4
   ```

   *(Running 1 worker with 4 threads and SQLite WAL mode avoids multi-process SQLite write contention while serving concurrent requests cleanly. Database schema initialization runs automatically and repeatably on startup.)*

4. **Required & Recommended Render Environment Variables:**
   - `BLOODLINE_ENV=production`
   - `BLOODLINE_SECRET_KEY=<generate a 32+ character random secret>`
   - `BLOODLINE_ADMIN_INVITE_CODE=<optional 16+ character secret code; omit to keep /register/admin disabled>`
   - One-time administrator bootstrap (set for initial boot, then remove `BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD` after verifying sign-in):
     - `BLOODLINE_BOOTSTRAP_ADMIN_EMAIL=<your-admin-email>`
     - `BLOODLINE_BOOTSTRAP_ADMIN_PASSWORD=<strong-unique-password>`
     - `BLOODLINE_BOOTSTRAP_ADMIN_NAME=<optional-admin-name>`
   - Never run `flask --app app seed-db` in production (demo seeding is blocked when `BLOODLINE_ENV=production`).

5. **SQLite Persistence Notice (Render Free):**
   - **SQLite data is NOT persistent on Render Free.** Render Free instances use an ephemeral filesystem, so `instance/bloodline.db` is cleared on every redeploy, restart, or service spin-down.
   - For persistent production storage, either attach a **Render Persistent Disk** (e.g., mounted at `/var/data` with `BLOODLINE_DB_PATH=/var/data/bloodline.db`) or migrate to a managed PostgreSQL database.

---

## Fictional Demo Login Credentials

All seeded entities and people are **100% fictional**:

| Role | Portal URL | Email | Password | Initial Status |
|---|---|---|---|---|
| **Administrator** | `/login/admin` | `admin@bloodline.demo` | `AdminDemo!2026` | `active` |
| **Hospital (Verified)** | `/login/hospital` | `hospital@metrogeneral.demo` | `HospitalDemo!2026` | `active` |
| **Hospital (Pending)** | `/login/hospital` | `pending.hospital@harborcare.demo` | `HospitalDemo!2026` | `pending` |
| **Blood Bank 1** | `/login/blood_bank` | `bank@riverdaleblood.demo` | `BankDemo!2026` | `active` |
| **Blood Bank 2** | `/login/blood_bank` | `bank@crestviewblood.demo` | `BankDemo!2026` | `active` |
| **Donor (O-, Riverdale)** | `/login/donor` | `donor.one@bloodline.demo` | `DonorDemo!2026` | `active` |
| **Donor (A+, Riverdale)** | `/login/donor` | `donor.two@bloodline.demo` | `DonorDemo!2026` | `active` |

---

## Running Tests

```bash
pytest -v
```
