-- BloodLine SQLite Database Schema
-- Enforces role integrity, organization verification status, inventory tracking,
-- emergency request prioritization, in-app notifications, and audit logging.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('donor', 'hospital', 'blood_bank', 'admin')),
    full_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('active', 'pending', 'suspended')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS donor_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')),
    city TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    phone_private TEXT NOT NULL DEFAULT '',
    availability_status TEXT NOT NULL DEFAULT 'available' CHECK (availability_status IN ('available', 'unavailable')),
    last_updated TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS organizations (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    org_type TEXT NOT NULL CHECK (org_type IN ('hospital', 'blood_bank')),
    org_name TEXT NOT NULL,
    license_number TEXT NOT NULL,
    city TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    contact_phone TEXT NOT NULL,
    verified_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_at TEXT
);

CREATE TABLE IF NOT EXISTS blood_inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bank_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')),
    blood_component TEXT NOT NULL CHECK (
        blood_component IN ('Whole Blood', 'Red Blood Cells', 'Platelets', 'Fresh Frozen Plasma', 'Cryoprecipitate')
    ),
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    collection_date TEXT NOT NULL,
    expiry_date TEXT NOT NULL,
    stock_status TEXT NOT NULL DEFAULT 'available' CHECK (
        stock_status IN ('available', 'reserved', 'expiring_soon', 'expired', 'depleted')
    ),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS blood_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hospital_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    blood_group TEXT NOT NULL CHECK (blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')),
    blood_component TEXT NOT NULL DEFAULT 'Whole Blood' CHECK (
        blood_component IN ('Whole Blood', 'Red Blood Cells', 'Platelets', 'Fresh Frozen Plasma', 'Cryoprecipitate')
    ),
    units_requested INTEGER NOT NULL CHECK (units_requested > 0),
    urgency TEXT NOT NULL DEFAULT 'routine' CHECK (urgency IN ('routine', 'urgent', 'emergency', 'critical')),
    priority_score INTEGER NOT NULL DEFAULT 1 CHECK (priority_score BETWEEN 1 AND 4),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'fulfilled', 'cancelled')),
    city TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    assigned_bank_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category TEXT NOT NULL DEFAULT 'system' CHECK (
        category IN ('emergency', 'request', 'inventory', 'account', 'system')
    ),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    related_request_id INTEGER REFERENCES blood_requests(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS request_responses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES blood_requests(id) ON DELETE CASCADE,
    bank_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    response_status TEXT NOT NULL CHECK (response_status IN ('in_progress', 'fulfilled', 'declined')),
    units_committed INTEGER NOT NULL DEFAULT 0 CHECK (units_committed >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS login_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    identifier TEXT NOT NULL UNIQUE,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    last_attempt_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_users_role_status ON users(role, status);
CREATE INDEX IF NOT EXISTS idx_donor_group_city_avail ON donor_profiles(blood_group, city, availability_status);
CREATE INDEX IF NOT EXISTS idx_org_type_city ON organizations(org_type, city);
CREATE INDEX IF NOT EXISTS idx_inventory_group_status ON blood_inventory(blood_group, stock_status);
CREATE INDEX IF NOT EXISTS idx_requests_priority_status ON blood_requests(priority_score DESC, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_recipient ON notifications(recipient_user_id, is_read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_request_responses_req ON request_responses(request_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at DESC);
