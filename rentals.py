"""Booking, search and inventory rules, kept apart from the Flask routes so they can be tested directly."""
from datetime import date, timedelta

VEHICLE_TYPES = ["Compact", "Sedan", "SUV", "Van","Sports Car"]
BRANCH = "Waterloo – King St N"
TAX_RATE = 0.13
MAX_RENTAL_DAYS = 30
RESERVED_WINDOW_DAYS = 2  # a car being picked up this soon is shown to staff as "Reserved"

EXTRAS = {
    "insurance": ("Extra insurance coverage", 15.00),
    "child_seat": ("Child seat", 8.00),
}

DAMAGE_AREAS = ["Front bumper", "Rear bumper", "Driver door", "Passenger door", "Hood",
                "Roof", "Windshield", "Wheel / tire", "Interior"]
DAMAGE_KINDS = ["Scratch", "Dent", "Chip", "Crack", "Stain", "Other"]
DAMAGE_STATUSES = {"needs_review": "Needs review", "repair_booked": "Repair booked", "fixed": "Fixed"}

# A car is bookable when it is in service and no confirmed booking overlaps the requested dates.
AVAILABLE_SQL = """
    SELECT v.* FROM vehicles v
    WHERE v.status = 'active'
      AND NOT EXISTS (
          SELECT 1 FROM reservations r
          WHERE r.vehicle_id = v.id
            AND r.status = 'confirmed'
            AND r.pickup_date < :dropoff
            AND r.return_date > :pickup
            -- a booking stops blocking the car once it was returned early and inspected
            -- (a car that failed inspection is held by its 'maintenance' status instead)
            AND NOT EXISTS (
                SELECT 1 FROM vehicle_returns vr
                WHERE vr.reservation_id = r.id
                  AND vr.inspection_status != 'pending'
                  AND vr.actual_return_date <= :pickup))
"""


def parse_trip(pickup, dropoff, today):
    """Turn the two date strings from a form into dates, or raise ValueError with a message for the user."""
    try:
        start, end = date.fromisoformat(pickup), date.fromisoformat(dropoff)
    except (TypeError, ValueError):
        raise ValueError("Please choose a pick-up and return date.")
    if start < today:
        raise ValueError("Pick-up date can't be in the past.")
    if end <= start:
        raise ValueError("Return date must be after the pick-up date.")
    if (end - start).days > MAX_RENTAL_DAYS:
        raise ValueError(f"Rentals can be at most {MAX_RENTAL_DAYS} days.")
    return start, end


def search_vehicles(db, pickup, dropoff, vtype=None, max_price=None, min_seats=None, sort="price_asc"):
    sql = AVAILABLE_SQL
    params = {"pickup": pickup.isoformat(), "dropoff": dropoff.isoformat()}
    if vtype:
        sql += " AND v.type = :vtype"
        params["vtype"] = vtype
    if max_price:
        sql += " AND v.daily_rate <= :max_price"
        params["max_price"] = max_price
    if min_seats:
        sql += " AND v.seats >= :min_seats"
        params["min_seats"] = min_seats
    sql += " ORDER BY v.daily_rate DESC" if sort == "price_desc" else " ORDER BY v.daily_rate"
    return db.execute(sql, params).fetchall()


def is_available(db, vehicle_id, pickup, dropoff):
    params = {"pickup": pickup.isoformat(), "dropoff": dropoff.isoformat(), "id": vehicle_id}
    return db.execute(AVAILABLE_SQL + " AND v.id = :id", params).fetchone() is not None


def quote(car, pickup, dropoff, extras=()):
    days = (dropoff - pickup).days
    base = car["daily_rate"] * days
    extras_total = sum(EXTRAS[e][1] for e in extras) * days
    taxes = round((base + extras_total) * TAX_RATE, 2)
    return {
        "days": days,
        "base": base,
        "extras": extras_total,
        "taxes": taxes,
        "total": round(base + extras_total + taxes, 2),
    }


def inventory(db, today):
    """Every in-service car with its status for today, as shown on the staff dashboard."""
    vehicles = db.execute(
        "SELECT * FROM vehicles WHERE status != 'retired' ORDER BY type, model").fetchall()
    bookings = db.execute(
        """SELECT r.vehicle_id, r.pickup_date, r.return_date,
                  vr.inspection_status AS return_status
           FROM reservations r
           LEFT JOIN vehicle_returns vr ON vr.reservation_id = r.id
           WHERE r.status = 'confirmed'
             AND ((vr.id IS NULL AND r.return_date >= ?) OR vr.inspection_status = 'pending')
           ORDER BY r.pickup_date""",
        [today.isoformat()]).fetchall()

    by_vehicle = {}
    for b in bookings:
        by_vehicle.setdefault(b["vehicle_id"], []).append(b)

    today_s = today.isoformat()
    soon = (today + timedelta(days=RESERVED_WINDOW_DAYS)).isoformat()
    rows = []
    for v in vehicles:
        booked = by_vehicle.get(v["id"], [])
        returned = next((b for b in booked if b["return_status"] == "pending"), None)
        booked = [b for b in booked if b["return_status"] is None]
        current = next((b for b in booked if b["pickup_date"] <= today_s), None)
        upcoming = next((b for b in booked if b["pickup_date"] > today_s), None)

        if v["status"] == "maintenance":
            status, next_booking = "Maintenance", "—"
        elif returned:
            status, next_booking = "Awaiting inspection", upcoming["pickup_date"] if upcoming else "None"
        elif current:
            status, next_booking = "On rent", f"Due {current['return_date']}"
        elif upcoming and upcoming["pickup_date"] <= soon:
            status, next_booking = "Reserved", upcoming["pickup_date"]
        else:
            status, next_booking = "Available", upcoming["pickup_date"] if upcoming else "None"

        rows.append({
            **dict(v),
            "state": status,
            "next_booking": next_booking,
            "due_today": bool(current and current["return_date"] == today_s),
        })
    return rows


# ---------- Rental history (customer) ----------

def rental_history(db, user_id, today):
    """Completed rentals for one customer, most recent first.

    A rental moves into the history once its return date has passed (rentals due back today still
    show as upcoming); cancelled bookings are included so the customer can see them, marked as such.
    """
    rows = db.execute(
        """SELECT r.id, r.pickup_date, r.return_date, r.total, r.status, r.extras, r.branch,
                  v.name, v.year, v.type, v.plate, v.image
                  , vr.actual_return_date, vr.inspection_status
           FROM reservations r JOIN vehicles v ON v.id = r.vehicle_id
           LEFT JOIN vehicle_returns vr ON vr.reservation_id = r.id
           WHERE r.user_id = ? AND (r.return_date < ? OR r.status = 'cancelled' OR vr.id IS NOT NULL)
           ORDER BY r.pickup_date DESC, r.id DESC""",
        [user_id, today.isoformat()]).fetchall()
    return [{**dict(r), "days": (date.fromisoformat(r["return_date"])
                                 - date.fromisoformat(r["pickup_date"])).days}
            for r in rows]


# ---------- Rental extensions (customer, RENT-1) ----------

def upcoming_rentals(db, user_id, today):
    """A customer's confirmed bookings that haven't ended yet, with how far each one can be extended."""
    rows = db.execute(
        """SELECT r.*, v.name, v.image, v.daily_rate, v.status AS vehicle_status,
                  (SELECT MIN(e.old_return_date) FROM extension_requests e
                    WHERE e.reservation_id = r.id AND e.status = 'approved') AS original_return
           FROM reservations r JOIN vehicles v ON v.id = r.vehicle_id
           WHERE r.user_id = ? AND r.status = 'confirmed' AND r.return_date >= ?
             AND NOT EXISTS (SELECT 1 FROM vehicle_returns vr WHERE vr.reservation_id = r.id)
           ORDER BY r.pickup_date""",
        [user_id, today.isoformat()]).fetchall()
    result = []
    for r in rows:
        limit = extension_limit(db, r)
        per_day = r["daily_rate"] + sum(EXTRAS[e][1] for e in r["extras"].split(",") if e in EXTRAS)
        result.append({**dict(r), "extend_until": limit.isoformat(),
                       "extend_from": (date.fromisoformat(r["return_date"]) + timedelta(days=1)).isoformat(),
                       "can_extend": r["vehicle_status"] == "active" and limit > date.fromisoformat(r["return_date"]),
                       "per_day": per_day})
    return result


DEMO_RETURN_CUSTOMER = "sam@example.com"


def ensure_demo_pending_return(db, today):
    """Make sure staff always have a customer return waiting for inspection.

    The seed data has no returns, and once a return is inspected it leaves the queue, so the staff
    returns page would be empty for a demo. If nothing is pending, the demo customer drops off the
    cheapest free car today, after a three-day rental.
    """
    if db.execute("SELECT 1 FROM vehicle_returns WHERE inspection_status = 'pending'").fetchone():
        return None
    customer = db.execute("SELECT id FROM users WHERE email = ?", [DEMO_RETURN_CUSTOMER]).fetchone()
    pickup = today - timedelta(days=3)
    car = db.execute(AVAILABLE_SQL + " ORDER BY v.daily_rate LIMIT 1",
                     {"pickup": pickup.isoformat(), "dropoff": today.isoformat()}).fetchone()
    if customer is None or car is None:
        return None
    reservation = db.execute(
        "INSERT INTO reservations (user_id, vehicle_id, pickup_date, return_date, branch, extras, total, status)"
        " VALUES (?, ?, ?, ?, ?, '', ?, 'confirmed')",
        [customer["id"], car["id"], pickup.isoformat(), today.isoformat(), BRANCH,
         quote(car, pickup, today)["total"]]).lastrowid
    cur = db.execute(
        """INSERT INTO vehicle_returns
           (reservation_id, vehicle_id, customer_id, actual_return_date,
            odometer, fuel_level, vehicle_condition, customer_notes)
           VALUES (?, ?, ?, ?, 24817, 75, 'good', 'Small scuff on the rear bumper, otherwise fine.')""",
        [reservation, car["id"], customer["id"], today.isoformat()])
    db.commit()
    return cur.lastrowid


def extension_limit(db, booking):
    """Latest return date a booking can be pushed to.

    Capped by the longest allowed rental and by the next confirmed booking of the same car
    (a rental may end on the same day the next one starts).
    """
    limit = date.fromisoformat(booking["pickup_date"]) + timedelta(days=MAX_RENTAL_DAYS)
    next_pickup = db.execute(
        "SELECT MIN(pickup_date) FROM reservations"
        " WHERE vehicle_id = ? AND id != ? AND status = 'confirmed' AND pickup_date >= ?",
        [booking["vehicle_id"], booking["id"], booking["return_date"]]).fetchone()[0]
    if next_pickup:
        limit = min(limit, date.fromisoformat(next_pickup))
    return limit


def check_extension(db, booking, car, new_return, today):
    """Approve or deny an extension request.

    Returns the price quote for the extra days, or raises ValueError with the reason it was denied.
    """
    current = date.fromisoformat(booking["return_date"])
    if booking["status"] != "confirmed":
        raise ValueError("Only confirmed bookings can be extended.")
    if current < today:
        raise ValueError("This rental has already ended, so it can't be extended.")
    if new_return <= current:
        raise ValueError("Choose a new return date after your current one.")
    if db.execute("SELECT 1 FROM vehicle_returns WHERE reservation_id = ?", [booking["id"]]).fetchone():
        raise ValueError("This vehicle has already been returned.")
    if car["status"] != "active":
        raise ValueError("This vehicle is due for maintenance and can't be kept longer. "
                         "Please return it on time or book another car.")
    pickup = date.fromisoformat(booking["pickup_date"])
    if (new_return - pickup).days > MAX_RENTAL_DAYS:
        raise ValueError(f"Rentals can be at most {MAX_RENTAL_DAYS} days in total, so the latest return "
                         f"date for this booking is {pickup + timedelta(days=MAX_RENTAL_DAYS)}.")
    limit = extension_limit(db, booking)
    if new_return > limit:
        if limit <= current:
            raise ValueError("Another customer has booked this car right after you, so it can't be "
                             "extended. You can book another car for the extra days.")
        raise ValueError(f"Another customer has booked this car from {limit}. "
                         f"The latest you can extend to is {limit}.")
    extras = [e for e in booking["extras"].split(",") if e in EXTRAS]
    return quote(car, current, new_return, extras)


# ---------- Reservations (staff) ----------

RESERVATION_VIEWS = {"current": "Upcoming & on rent", "past": "Completed", "cancelled": "Cancelled", "all": "All"}


def booking_state(row, today):
    """Plain-language status of a booking for the staff Reservations page."""
    if row["status"] == "cancelled":
        return "Cancelled"
    if row["return_status"] == "pending":
        return "Awaiting inspection"
    if row["return_status"] or row["return_date"] < today:
        return "Completed"
    return "On rent" if row["pickup_date"] <= today else "Upcoming"


def staff_reservations(db, today, view="current", q=""):
    """Bookings for the staff Reservations page, filtered by view and a customer / car / booking search."""
    t = today.isoformat()
    where = {
        "current": "r.status = 'confirmed' AND vr.id IS NULL AND r.return_date >= :t",
        "past": "r.status = 'confirmed' AND (vr.id IS NOT NULL OR r.return_date < :t)",
        "cancelled": "r.status = 'cancelled'",
    }.get(view, "1 = 1")
    order = "r.pickup_date" if view == "current" else "r.pickup_date DESC"
    rows = db.execute(
        f"""SELECT r.*, v.name, v.plate, u.name AS customer_name, u.email AS customer_email,
                   vr.inspection_status AS return_status,
                   (SELECT MIN(e.old_return_date) FROM extension_requests e
                     WHERE e.reservation_id = r.id AND e.status = 'approved') AS original_return
            FROM reservations r
            JOIN vehicles v ON v.id = r.vehicle_id
            JOIN users u ON u.id = r.user_id
            LEFT JOIN vehicle_returns vr ON vr.reservation_id = r.id
            WHERE {where}
              AND (:q = '' OR u.name LIKE :like OR u.email LIKE :like OR v.name LIKE :like
                   OR v.plate LIKE :like OR CAST(r.id AS TEXT) = :q)
            ORDER BY {order}, r.id""",
        {"t": t, "q": q, "like": f"%{q}%"}).fetchall()
    return [{**dict(r), "state": booking_state(r, t),
             "can_cancel": r["status"] == "confirmed" and r["pickup_date"] > t,
             "can_edit": r["status"] == "confirmed" and not r["return_status"] and r["return_date"] >= t}
            for r in rows]

def change_extras(db, booking, car, new_extras, today):
    """Staff change the extras on a booking (e.g. add a child seat) and the total follows.

    Extras are charged for every day of the rental, so the total moves by the difference between the
    price of the whole booking with the new extras and with the old ones. Returns the new total, or
    raises ValueError with the reason the change isn't allowed.
    """
    if booking["status"] != "confirmed":
        raise ValueError("Only confirmed bookings can be changed.")
    if db.execute("SELECT 1 FROM vehicle_returns WHERE reservation_id = ?", [booking["id"]]).fetchone():
        raise ValueError("This vehicle has already been returned, so the booking can't be changed.")
    if date.fromisoformat(booking["return_date"]) < today:
        raise ValueError("This rental has already ended, so the booking can't be changed.")
    new_extras = [e for e in dict.fromkeys(new_extras)]
    if any(e not in EXTRAS for e in new_extras):
        raise ValueError("Unknown extra selected.")
    pickup = date.fromisoformat(booking["pickup_date"])
    dropoff = date.fromisoformat(booking["return_date"])
    old_extras = [e for e in booking["extras"].split(",") if e in EXTRAS]
    change = (quote(car, pickup, dropoff, new_extras)["total"]
              - quote(car, pickup, dropoff, old_extras)["total"])
    return round(booking["total"] + change, 2)


def extension_log(db, limit=50):
    """Most recent extension requests, approved and denied, newest first."""
    return db.execute(
        """SELECT e.*, r.user_id, v.name, v.plate, u.name AS customer_name
           FROM extension_requests e
           JOIN reservations r ON r.id = e.reservation_id
           JOIN vehicles v ON v.id = r.vehicle_id
           JOIN users u ON u.id = r.user_id
           ORDER BY e.requested_at DESC, e.id DESC LIMIT ?""", [limit]).fetchall()


# ---------- Fleet management (staff) ----------

VEHICLE_STATUSES = {"active": "Active", "maintenance": "In maintenance", "retired": "Retired"}
TRANSMISSIONS = ["Automatic", "Manual"]
FUELS = ["Gasoline", "Hybrid", "Electric", "Diesel"]
MIN_YEAR = 1990


def parse_vehicle(form, this_year):
    """Validate the add/edit vehicle form. Returns a dict of clean values or raises ValueError."""
    def text(field, label, max_len=40):
        value = (form.get(field) or "").strip()
        if not value:
            raise ValueError(f"{label} is required.")
        if len(value) > max_len:
            raise ValueError(f"{label} must be at most {max_len} characters.")
        return value

    def number(field, label, cast, low, high):
        try:
            value = cast(form.get(field))
        except (TypeError, ValueError):
            raise ValueError(f"{label} must be a number.")
        if not low <= value <= high:
            raise ValueError(f"{label} must be between {low} and {high}.")
        return value

    vehicle = {
        "make": text("make", "Make"),
        "model": text("model", "Model"),
        "plate": text("plate", "Plate", 10).upper(),
        "year": number("year", "Year", int, MIN_YEAR, this_year + 1),
        "seats": number("seats", "Seating capacity", int, 1, 15),
        "daily_rate": number("daily_rate", "Daily rate", float, 1, 1000),
        "type": form.get("type"),
        "transmission": form.get("transmission"),
        "fuel": form.get("fuel"),
        "status": form.get("status", "active"),
    }
    if vehicle["daily_rate"] != round(vehicle["daily_rate"], 2):
        raise ValueError("Daily rate can have at most two decimal places.")
    if vehicle["type"] not in VEHICLE_TYPES:
        raise ValueError("Choose a vehicle type.")
    if vehicle["transmission"] not in TRANSMISSIONS:
        raise ValueError("Choose a transmission.")
    if vehicle["fuel"] not in FUELS:
        raise ValueError("Choose a fuel type.")
    if vehicle["status"] not in ("active", "maintenance"):
        raise ValueError("Availability must be Active or In maintenance. Use Retire to remove a car.")
    return vehicle


def upcoming_bookings(db, vehicle_id, today):
    """Confirmed bookings that have not finished yet; a car with any of these can't be retired."""
    return db.execute(
        "SELECT id, pickup_date, return_date FROM reservations"
        " WHERE vehicle_id = ? AND status = 'confirmed' AND return_date > ? ORDER BY pickup_date",
        [vehicle_id, today.isoformat()]).fetchall()


# ---------- Vehicle utilization report (staff) ----------

def overlap_days(pickup, return_date, start, end):
    """Days of a rental [pickup, return_date) that fall inside the report range [start, end] (inclusive)."""
    first = max(pickup, start)
    last = min(return_date, end + timedelta(days=1))
    return max(0, (last - first).days)


def utilization(db, start, end):
    """Per-category rental statistics for the inclusive date range [start, end].

    For each vehicle type:
      rentals        - confirmed rentals that overlap the range
      rental_days    - rented days that fall inside the range
      fleet          - cars that could have been rented: in service, or rented during the range
      rentals_per_car- rental frequency (rentals / fleet)
      utilization    - rental_days / (fleet * days in range), as a percentage
      avg_length     - average full length of those rentals, in days
    """
    if end < start:
        raise ValueError("The end date must be on or after the start date.")
    range_days = (end - start).days + 1

    bookings = db.execute(
        """SELECT r.vehicle_id, r.pickup_date, r.return_date, v.type
           FROM reservations r JOIN vehicles v ON v.id = r.vehicle_id
           WHERE r.status = 'confirmed' AND r.pickup_date <= :end AND r.return_date > :start""",
        {"start": start.isoformat(), "end": end.isoformat()}).fetchall()
    vehicles = db.execute("SELECT id, type, status FROM vehicles").fetchall()

    rented_ids = {b["vehicle_id"] for b in bookings}
    stats = {t: {"type": t, "rentals": 0, "rental_days": 0, "total_length": 0, "fleet": 0}
             for t in VEHICLE_TYPES}
    for v in vehicles:
        if v["status"] != "retired" or v["id"] in rented_ids:
            stats[v["type"]]["fleet"] += 1
    for b in bookings:
        pickup, ret = date.fromisoformat(b["pickup_date"]), date.fromisoformat(b["return_date"])
        s = stats[b["type"]]
        s["rentals"] += 1
        s["rental_days"] += overlap_days(pickup, ret, start, end)
        s["total_length"] += (ret - pickup).days

    rows = []
    for s in stats.values():
        capacity = s["fleet"] * range_days
        rows.append({
            **s,
            "rentals_per_car": round(s["rentals"] / s["fleet"], 2) if s["fleet"] else 0.0,
            "utilization": round(100 * s["rental_days"] / capacity, 1) if capacity else 0.0,
            "avg_length": round(s["total_length"] / s["rentals"], 1) if s["rentals"] else 0.0,
        })
    total_fleet = sum(r["fleet"] for r in rows)
    total_days = sum(r["rental_days"] for r in rows)
    totals = {
        "rentals": sum(r["rentals"] for r in rows),
        "rental_days": total_days,
        "fleet": total_fleet,
        "utilization": round(100 * total_days / (total_fleet * range_days), 1) if total_fleet else 0.0,
    }
    return {"rows": rows, "totals": totals, "range_days": range_days}
