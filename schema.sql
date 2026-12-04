DROP TABLE IF EXISTS faq_entries;
DROP TABLE IF EXISTS support_messages;
DROP TABLE IF EXISTS vehicle_returns;
DROP TABLE IF EXISTS extension_requests;
DROP TABLE IF EXISTS damage_reports;
DROP TABLE IF EXISTS reservations;
DROP TABLE IF EXISTS vehicles;
DROP TABLE IF EXISTS users;

CREATE TABLE users (
    id            INTEGER PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('customer', 'staff'))
);

CREATE TABLE vehicles (
    id           INTEGER PRIMARY KEY,
    make         TEXT NOT NULL,
    model        TEXT NOT NULL,
    name         TEXT GENERATED ALWAYS AS (make || ' ' || model) VIRTUAL,  -- display name, e.g. "Toyota Corolla"
    year         INTEGER NOT NULL,
    plate        TEXT NOT NULL UNIQUE,
    type         TEXT NOT NULL CHECK (type IN ('Compact', 'Sedan', 'SUV', 'Van', 'Sports Car')),
    seats        INTEGER NOT NULL CHECK (seats > 0),
    daily_rate   REAL NOT NULL CHECK (daily_rate > 0),
    transmission TEXT NOT NULL,
    fuel         TEXT NOT NULL,
    image        TEXT,  -- file name under static/cars/
    status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'maintenance', 'retired'))
);

-- A booking holds the car from pickup_date up to (and including the morning of) return_date,
-- so one rental can end on the same day the next one starts.
CREATE TABLE reservations (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    vehicle_id  INTEGER NOT NULL REFERENCES vehicles(id),
    pickup_date TEXT NOT NULL,
    return_date TEXT NOT NULL,
    branch      TEXT NOT NULL,
    extras      TEXT NOT NULL DEFAULT '',
    total       REAL NOT NULL,
    status      TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled')),
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (return_date > pickup_date)
);

CREATE TABLE damage_reports (
    id          INTEGER PRIMARY KEY,
    vehicle_id  INTEGER NOT NULL REFERENCES vehicles(id),
    area        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL CHECK (source IN ('staff', 'customer')),
    status      TEXT NOT NULL DEFAULT 'needs_review' CHECK (status IN ('needs_review', 'repair_booked', 'fixed')),
    reported_at TEXT NOT NULL DEFAULT (date('now', 'localtime'))
);

-- Every extension a customer asks for (RENT-1), approved or denied, so staff can see the demand.
CREATE TABLE extension_requests (
    id                 INTEGER PRIMARY KEY,
    reservation_id     INTEGER NOT NULL REFERENCES reservations(id),
    old_return_date    TEXT NOT NULL,
    requested_return   TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('approved', 'denied')),
    extra_cost         REAL NOT NULL DEFAULT 0,
    reason             TEXT NOT NULL DEFAULT '',  -- why it was denied, shown to the customer
    requested_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX idx_reservations_vehicle ON reservations(vehicle_id, pickup_date, return_date);
CREATE INDEX idx_reservations_user ON reservations(user_id, pickup_date);

-- table for values correlated to returning a vehicle.
CREATE TABLE vehicle_returns (
    id                  INTEGER PRIMARY KEY,
    reservation_id      INTEGER NOT NULL UNIQUE REFERENCES reservations(id),
    vehicle_id          INTEGER NOT NULL REFERENCES vehicles(id),
    customer_id         INTEGER NOT NULL REFERENCES users(id),
    actual_return_date  TEXT NOT NULL DEFAULT (date('now', 'localtime')),
    odometer            INTEGER NOT NULL CHECK (odometer >= 0),
    fuel_level          INTEGER NOT NULL CHECK (fuel_level BETWEEN 0 AND 100),
    vehicle_condition   TEXT NOT NULL CHECK (vehicle_condition IN ('excellent', 'good', 'fair', 'poor')),
    customer_notes      TEXT NOT NULL DEFAULT '',
    inspection_status   TEXT NOT NULL DEFAULT 'pending'
                        CHECK (inspection_status IN ('pending', 'passed', 'maintenance')),
    inspection_notes    TEXT NOT NULL DEFAULT '',
    inspected_by        INTEGER REFERENCES users(id),
    inspected_at        TEXT
);

-- Help center (SUP-1): questions customers send to staff from the Help page, and staff replies.
CREATE TABLE support_messages (
    id              INTEGER PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    reservation_id  INTEGER REFERENCES reservations(id),  -- optional booking the question is about
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered')),
    reply           TEXT NOT NULL DEFAULT '',
    replied_by      INTEGER REFERENCES users(id),
    replied_at      TEXT,
    customer_seen   INTEGER NOT NULL DEFAULT 1,  -- 0 while a staff reply is unread by the customer
    created_at      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX idx_support_messages_status ON support_messages(status, created_at);

-- Help center FAQ, editable by staff. Answers may use {max_days}, {tax}, {extras} and {branch},
-- which are filled in from the booking rules in rentals.py when the page is shown.
CREATE TABLE faq_entries (
    id        INTEGER PRIMARY KEY,
    topic     TEXT NOT NULL,
    question  TEXT NOT NULL,
    answer    TEXT NOT NULL,
    position  INTEGER NOT NULL DEFAULT 0
);

-- Bumped whenever the tables change, so db.py knows to rebuild an older rental.db.
PRAGMA user_version = 5;
