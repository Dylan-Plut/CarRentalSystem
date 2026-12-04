"""Car Rental System (Group 31).

Customer app: sign in, search & filter cars, view details, reserve, rental history, rental extensions,
self-service returns, help center (FAQ and messages to staff).
Staff portal: vehicle availability dashboard, fleet management (add / edit / retire) with damage log,
reservations and extension requests, return inspections, customer messages, FAQ editor,
vehicle utilization report.
"""
import os
import sqlite3
import uuid
from collections import Counter
from datetime import date, timedelta
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

import db as database
import rentals
import support
from db import get_db

MAX_PHOTO_MB = 5
# File signatures for the photo formats staff may upload (checked on content, not just the name).
PHOTO_TYPES = {"jpg": (b"\xff\xd8\xff",), "png": (b"\x89PNG\r\n\x1a\n",), "webp": (b"RIFF",)}

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
    DATABASE=os.environ.get("DATABASE", str(Path(app.root_path) / "rental.db")),
    CAR_UPLOAD_DIR=str(Path(app.static_folder) / "cars" / "uploads"),
    MAX_CONTENT_LENGTH=MAX_PHOTO_MB * 1024 * 1024,
)
database.init_app(app)


@app.context_processor
def template_globals():
    values = {"today": date.today().isoformat(), "branch": rentals.BRANCH}
    role = session.get("role")
    if role == "customer":
        values["unread_replies"] = get_db().execute(
            "SELECT COUNT(*) FROM support_messages WHERE user_id = ? AND customer_seen = 0",
            [session["user_id"]]).fetchone()[0]
    elif role == "staff":
        db = get_db()
        values["open_messages"] = db.execute(
            "SELECT COUNT(*) FROM support_messages WHERE status = 'open'").fetchone()[0]
        values["pending_returns"] = db.execute(
            "SELECT COUNT(*) FROM vehicle_returns WHERE inspection_status = 'pending'").fetchone()[0]
    return values


@app.template_filter("extra_name")
def extra_name(key):
    return rentals.EXTRAS.get(key, (key,))[0]


def login_required(role):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if session.get("role") != role:
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


# ---------- Sign in (routes by role) ----------

@app.get("/")
def index():
    if session.get("role") == "staff":
        return redirect(url_for("dashboard"))
    if session.get("role") == "customer":
        return redirect(url_for("search"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = get_db().execute("SELECT * FROM users WHERE email = ?", [email]).fetchone()
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session.update(user_id=user["id"], role=user["role"], name=user["name"])
            if user["role"] == "staff":
                rentals.ensure_demo_pending_return(get_db(), date.today())
            return redirect(url_for("index"))
        flash("Email or password is incorrect.")
    return render_template("login.html")


@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- Customer app ----------

def default_trip():
    start = date.today() + timedelta(days=1)
    return start, start + timedelta(days=3)


@app.get("/search")
@login_required("customer")
def search():
    args = request.args
    try:
        pickup, dropoff = rentals.parse_trip(args["pickup"], args["dropoff"], date.today())
    except KeyError:
        pickup, dropoff = default_trip()
    except ValueError as e:
        flash(str(e))
        pickup, dropoff = default_trip()

    vtype = args.get("type") if args.get("type") in rentals.VEHICLE_TYPES else None
    max_price = args.get("max_price", 150, type=int)
    min_seats = args.get("seats", type=int)
    sort = args.get("sort", "price_asc")

    cars = rentals.search_vehicles(get_db(), pickup, dropoff, vtype, max_price, min_seats, sort)
    filters = {"pickup": pickup.isoformat(), "dropoff": dropoff.isoformat(), "type": vtype,
               "max_price": max_price, "seats": min_seats, "sort": sort}
    return render_template("search.html", cars=cars, f=filters, types=rentals.VEHICLE_TYPES)


def load_car(vehicle_id):
    car = get_db().execute(
        "SELECT * FROM vehicles WHERE id = ? AND status != 'retired'", [vehicle_id]).fetchone()
    if car is None:
        abort(404)
    return car


@app.get("/vehicles/<int:vehicle_id>")
@login_required("customer")
def vehicle(vehicle_id):
    car = load_car(vehicle_id)
    try:
        pickup, dropoff = rentals.parse_trip(
            request.args.get("pickup"), request.args.get("dropoff"), date.today())
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("search"))

    db = get_db()
    damage = db.execute(
        "SELECT * FROM damage_reports WHERE vehicle_id = ? AND status != 'fixed' ORDER BY reported_at DESC",
        [vehicle_id]).fetchall()
    return render_template(
        "vehicle.html", car=car, damage=damage, extras=rentals.EXTRAS, tax_rate=rentals.TAX_RATE,
        pickup=pickup.isoformat(), dropoff=dropoff.isoformat(),
        q=rentals.quote(car, pickup, dropoff),
        available=rentals.is_available(db, vehicle_id, pickup, dropoff))


@app.post("/vehicles/<int:vehicle_id>/reserve")
@login_required("customer")
def reserve(vehicle_id):
    car = load_car(vehicle_id)
    try:
        pickup, dropoff = rentals.parse_trip(
            request.form.get("pickup"), request.form.get("dropoff"), date.today())
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("search"))
    extras = [e for e in request.form.getlist("extras") if e in rentals.EXTRAS]

    db = get_db()
    # Take the write lock before checking, so two customers can't both book the last free slot.
    db.execute("BEGIN IMMEDIATE")
    if not rentals.is_available(db, vehicle_id, pickup, dropoff):
        db.rollback()
        flash("Sorry, that car was just booked for those dates. Please pick another.")
        return redirect(url_for("search", pickup=pickup.isoformat(), dropoff=dropoff.isoformat()))

    total = rentals.quote(car, pickup, dropoff, extras)["total"]
    cur = db.execute(
        "INSERT INTO reservations (user_id, vehicle_id, pickup_date, return_date, branch, extras, total)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        [session["user_id"], vehicle_id, pickup.isoformat(), dropoff.isoformat(),
         rentals.BRANCH, ",".join(extras), total])
    db.commit()
    return redirect(url_for("my_rentals", confirmed=cur.lastrowid))


@app.get("/rentals")
@login_required("customer")
def my_rentals():
    db = get_db()
    today = date.today()
    upcoming = rentals.upcoming_rentals(db, session["user_id"], today)
    history = rentals.rental_history(db, session["user_id"], today)
    return render_template("rentals.html", upcoming=upcoming, history=history, tax_rate=rentals.TAX_RATE,
                           confirmed=request.args.get("confirmed", type=int))


@app.post("/rentals/<int:reservation_id>/extend")
@login_required("customer")
def extend_rental(reservation_id):
    db = get_db()
    # Lock first so nobody can book the car for the extra days between our check and the update.
    db.execute("BEGIN IMMEDIATE")
    booking = db.execute("SELECT * FROM reservations WHERE id = ? AND user_id = ?",
                         [reservation_id, session["user_id"]]).fetchone()
    if booking is None:
        db.rollback()
        abort(404)  # not this customer's booking
    car = db.execute("SELECT * FROM vehicles WHERE id = ?", [booking["vehicle_id"]]).fetchone()
    requested = request.form.get("return_date", "")
    try:
        try:
            new_return = date.fromisoformat(requested)
        except ValueError:
            raise ValueError("Choose a new return date.") from None
        q = rentals.check_extension(db, booking, car, new_return, date.today())
    except ValueError as e:
        db.rollback()
        if requested:
            db.execute(
                "INSERT INTO extension_requests (reservation_id, old_return_date, requested_return, status, reason)"
                " VALUES (?, ?, ?, 'denied', ?)", [reservation_id, booking["return_date"], requested[:10], str(e)])
            db.commit()
        flash(f"Extension denied. {e}")
        return redirect(url_for("my_rentals"))

    db.execute("UPDATE reservations SET return_date = ?, total = ROUND(total + ?, 2) WHERE id = ?",
               [new_return.isoformat(), q["total"], reservation_id])
    db.execute(
        "INSERT INTO extension_requests (reservation_id, old_return_date, requested_return, status, extra_cost)"
        " VALUES (?, ?, ?, 'approved', ?)", [reservation_id, booking["return_date"], new_return.isoformat(), q["total"]])
    db.commit()
    flash(f"Extension approved. {car['name']} is now due back {new_return} "
          f"({q['days']} extra day{'s' if q['days'] != 1 else ''}, ${q['total']:.2f}).", "ok")
    return redirect(url_for("my_rentals"))


# ---------- Help center (SUP-1) ----------

@app.get("/help")
def help_center():
    db = get_db()
    messages, bookings = [], []
    if session.get("role") == "customer":
        messages = db.execute(
            """SELECT m.*, v.name AS vehicle_name FROM support_messages m
               LEFT JOIN reservations r ON r.id = m.reservation_id
               LEFT JOIN vehicles v ON v.id = r.vehicle_id
               WHERE m.user_id = ? ORDER BY m.created_at DESC, m.id DESC""",
            [session["user_id"]]).fetchall()
        bookings = customer_bookings(db, session["user_id"])
        # Opening the Help page counts as reading any new replies.
        db.execute("UPDATE support_messages SET customer_seen = 1 WHERE user_id = ? AND customer_seen = 0",
                   [session["user_id"]])
        db.commit()
    return render_template("help.html", faq=support.faq(db), messages=messages, bookings=bookings,
                           limits={"subject": support.SUBJECT_MAX, "body": support.MESSAGE_MAX})


def customer_bookings(db, user_id):
    """A customer's bookings, newest first, for the 'Which booking?' list on the contact form."""
    return db.execute(
        """SELECT r.id, r.pickup_date, r.return_date, v.name FROM reservations r
           JOIN vehicles v ON v.id = r.vehicle_id WHERE r.user_id = ?
           ORDER BY r.pickup_date DESC""", [user_id]).fetchall()


@app.post("/help/messages")
@login_required("customer")
def send_message():
    db = get_db()
    bookings = customer_bookings(db, session["user_id"])
    try:
        subject, body, booking = support.parse_message(request.form, {b["id"] for b in bookings})
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("help_center", _anchor="contact"))
    db.execute("INSERT INTO support_messages (user_id, reservation_id, subject, body) VALUES (?, ?, ?, ?)",
               [session["user_id"], booking, subject, body])
    db.commit()
    flash("Message sent. Staff will reply here on the Help page.", "ok")
    return redirect(url_for("help_center", _anchor="messages"))


@app.route("/rentals/<int:reservation_id>/return", methods=["GET", "POST"])
@login_required("customer")
def submit_return(reservation_id):
    db = get_db()
    reservation = db.execute(
        """SELECT r.*, v.name, v.image, v.plate, vr.id AS return_id
           FROM reservations r JOIN vehicles v ON v.id = r.vehicle_id
           LEFT JOIN vehicle_returns vr ON vr.reservation_id = r.id
           WHERE r.id = ? AND r.user_id = ?""",
        [reservation_id, session["user_id"]]).fetchone()
    if reservation is None:
        abort(404)
    if reservation["status"] != "confirmed" or reservation["pickup_date"] > date.today().isoformat():
        flash("This rental is not eligible for a return yet.")
        return redirect(url_for("my_rentals"))
    if reservation["return_id"]:
        flash("A return has already been submitted for this rental.")
        return redirect(url_for("my_rentals"))

    if request.method == "POST":
        form = request.form
        try:
            odometer = int(form.get("odometer", ""))
            fuel_level = int(form.get("fuel_level", ""))
        except (TypeError, ValueError):
            flash("Enter a valid odometer reading and fuel level.")
            return render_template("return_form.html", r=reservation, form=form)
        condition = form.get("vehicle_condition")
        notes = (form.get("customer_notes") or "").strip()
        if odometer < 0:
            flash("Odometer reading cannot be negative")
        elif not (0 <= fuel_level <= 100):
            flash("Fuel level must be between 0 and 100.")
        elif condition not in ("excellent", "good", "fair", "poor"):
            flash("Choose the vehicle's condition.")
        elif len(notes) > 500:
            flash("Notes must be 500 characters or fewer.")
        else:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT id FROM vehicle_returns WHERE reservation_id = ?", [reservation_id]).fetchone()
            if existing:
                db.rollback()
                flash("A return has already been submitted for this rental.")
            else:
                db.execute(
                    """INSERT INTO vehicle_returns
                       (reservation_id, vehicle_id, customer_id, actual_return_date,
                        odometer, fuel_level, vehicle_condition, customer_notes)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    [reservation_id, reservation["vehicle_id"], session["user_id"],
                     date.today().isoformat(), odometer, fuel_level, condition, notes])
                db.commit()
                flash("Return submitted. The vehicle will be available after staff inspection.", "ok")
                return redirect(url_for("my_rentals"))
        return render_template("return_form.html", r=reservation, form=form)

    return render_template("return_form.html", r=reservation, form={})

# ---------- Staff portal ----------

@app.get("/staff")
@login_required("staff")
def dashboard():
    rows = rentals.inventory(get_db(), date.today())
    counts = Counter(r["state"] for r in rows)
    due_today = sum(r["due_today"] for r in rows)

    vtype = request.args.get("type", "")
    state = request.args.get("state", "")
    q = request.args.get("q", "").strip().lower()
    shown = [r for r in rows
             if (not vtype or r["type"] == vtype)
             and (not state or r["state"] == state)
             and (not q or q in r["name"].lower() or q in r["plate"].lower())]
    return render_template("dashboard.html", rows=shown, counts=counts, due_today=due_today,
                           types=rentals.VEHICLE_TYPES, f={"type": vtype, "state": state, "q": q})


@app.get("/staff/fleet")
@login_required("staff")
def fleet():
    show = request.args.get("show", "active")
    q = request.args.get("q", "").strip()
    sql = """SELECT v.*, (SELECT COUNT(*) FROM damage_reports d
                          WHERE d.vehicle_id = v.id AND d.status != 'fixed') AS open_damage
             FROM vehicles v WHERE (v.name LIKE :q OR v.plate LIKE :q)"""
    if show == "active":
        sql += " AND v.status != 'retired'"
    db = get_db()
    vehicles = db.execute(sql + " ORDER BY v.type, v.make, v.model", {"q": f"%{q}%"}).fetchall()

    selected_id = request.args.get("vehicle", type=int)
    selected = next((v for v in vehicles if v["id"] == selected_id), None)
    if selected is None and selected_id:
        # A car hidden by the current filter (e.g. just retired) can still be opened directly.
        selected = db.execute("SELECT v.*, 0 AS open_damage FROM vehicles v WHERE v.id = ?",
                              [selected_id]).fetchone()
    if selected is None and vehicles:
        selected = vehicles[0]
    damage, upcoming = [], []
    if selected:
        damage = db.execute(
            "SELECT * FROM damage_reports WHERE vehicle_id = ? ORDER BY reported_at DESC, id DESC",
            [selected["id"]]).fetchall()
        upcoming = rentals.upcoming_bookings(db, selected["id"], date.today())
    return render_template("fleet.html", vehicles=vehicles, selected=selected, damage=damage,
                           upcoming=upcoming,
                           f={"show": show, "q": q}, areas=rentals.DAMAGE_AREAS,
                           kinds=rentals.DAMAGE_KINDS, statuses=rentals.DAMAGE_STATUSES,
                           **vehicle_form_options())


def vehicle_form_options():
    return {"types": rentals.VEHICLE_TYPES, "transmissions": rentals.TRANSMISSIONS,
            "fuels": rentals.FUELS, "vehicle_statuses": rentals.VEHICLE_STATUSES,
            "max_year": date.today().year + 1, "min_year": rentals.MIN_YEAR}


def car_photo(make, model):
    """Use a stock photo from static/cars/ if one exists for this make and model."""
    name = f"{make}-{model}".lower().replace(" ", "-") + ".jpg"
    return name if (Path(app.static_folder) / "cars" / name).exists() else None


def read_photo_upload():
    """Return (bytes, extension) for an uploaded vehicle photo, None if none was chosen.

    Raises ValueError if the file isn't a JPEG, PNG or WebP image."""
    file = request.files.get("photo")
    if file is None or not file.filename:
        return None
    data = file.read()
    for ext, signatures in PHOTO_TYPES.items():
        if any(data.startswith(sig) for sig in signatures) and (ext != "webp" or data[8:12] == b"WEBP"):
            return data, ext
    raise ValueError("Vehicle photo must be a JPEG, PNG or WebP image.")


def save_photo(photo):
    """Write an uploaded photo to the upload folder; returns its path relative to static/cars/."""
    data, ext = photo
    folder = Path(app.config["CAR_UPLOAD_DIR"])
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{ext}"
    (folder / name).write_bytes(data)
    return f"uploads/{name}"


def delete_photo(image):
    """Remove a previously uploaded photo (stock photos in static/cars/ are never deleted)."""
    if image and image.startswith("uploads/"):
        (Path(app.config["CAR_UPLOAD_DIR"]) / image.removeprefix("uploads/")).unlink(missing_ok=True)


@app.errorhandler(413)
def upload_too_large(_error):
    flash(f"Vehicle photo is too large (max {MAX_PHOTO_MB} MB).")
    return redirect(request.referrer or url_for("fleet"))


@app.route("/staff/vehicles/new", methods=["GET", "POST"])
@login_required("staff")
def add_vehicle():
    form = request.form
    if request.method == "POST":
        try:
            v = rentals.parse_vehicle(form, date.today().year)
            photo = read_photo_upload()
        except ValueError as e:
            flash(str(e))
        else:
            db = get_db()
            image = save_photo(photo) if photo else car_photo(v["make"], v["model"])
            try:
                cur = db.execute(
                    "INSERT INTO vehicles (make, model, year, plate, type, seats, daily_rate,"
                    " transmission, fuel, status, image) VALUES (:make, :model, :year, :plate, :type,"
                    " :seats, :daily_rate, :transmission, :fuel, :status, :image)",
                    {**v, "image": image})
                db.commit()
            except sqlite3.IntegrityError:
                if photo:
                    delete_photo(image)
                flash(f"A vehicle with plate {v['plate']} already exists.")
            else:
                flash(f"{v['make']} {v['model']} added to the fleet.", "ok")
                return redirect(url_for("fleet", vehicle=cur.lastrowid))
    return render_template("vehicle_form.html", v=form, **vehicle_form_options())


@app.post("/staff/vehicles/<int:vehicle_id>/edit")
@login_required("staff")
def edit_vehicle(vehicle_id):
    db = get_db()
    car = db.execute("SELECT * FROM vehicles WHERE id = ?", [vehicle_id]).fetchone()
    if car is None:
        abort(404)
    if car["status"] == "retired":
        flash("Retired vehicles can't be edited. Reinstate it first.")
        return redirect(url_for("fleet", vehicle=vehicle_id, show="all"))
    try:
        v = rentals.parse_vehicle(request.form, date.today().year)
        photo = read_photo_upload()
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("fleet", vehicle=vehicle_id))
    # A new upload replaces the current photo; otherwise keep it (or fall back to a stock photo).
    image = save_photo(photo) if photo else (car["image"] or car_photo(v["make"], v["model"]))
    try:
        db.execute(
            "UPDATE vehicles SET make = :make, model = :model, year = :year, plate = :plate, type = :type,"
            " seats = :seats, daily_rate = :daily_rate, transmission = :transmission, fuel = :fuel,"
            " status = :status, image = :image WHERE id = :id",
            {**v, "image": image, "id": vehicle_id})
        db.commit()
    except sqlite3.IntegrityError:
        if photo:
            delete_photo(image)
        flash(f"A vehicle with plate {v['plate']} already exists.")
        return redirect(url_for("fleet", vehicle=vehicle_id))
    if photo:
        delete_photo(car["image"])
    flash("Vehicle details saved.", "ok")
    return redirect(url_for("fleet", vehicle=vehicle_id))


@app.post("/staff/vehicles/<int:vehicle_id>/retire")
@login_required("staff")
def retire_vehicle(vehicle_id):
    db = get_db()
    car = db.execute("SELECT * FROM vehicles WHERE id = ?", [vehicle_id]).fetchone()
    if car is None:
        abort(404)
    if request.form.get("action") == "reinstate":
        db.execute("UPDATE vehicles SET status = 'active' WHERE id = ? AND status = 'retired'", [vehicle_id])
        db.commit()
        flash(f"{car['name']} is back in the fleet.", "ok")
        return redirect(url_for("fleet", vehicle=vehicle_id))

    db.execute("BEGIN IMMEDIATE")  # no new booking can sneak in between the check and the update
    booked = rentals.upcoming_bookings(db, vehicle_id, date.today())
    if booked:
        db.rollback()
        flash(f"{car['name']} has {len(booked)} upcoming booking{'s' if len(booked) > 1 else ''}"
              " and can't be retired until they are finished or cancelled.")
        return redirect(url_for("fleet", vehicle=vehicle_id))
    db.execute("UPDATE vehicles SET status = 'retired' WHERE id = ?", [vehicle_id])
    db.commit()
    flash(f"{car['name']} retired. It no longer appears to customers.", "ok")
    return redirect(url_for("fleet", vehicle=vehicle_id, show="all"))


@app.get("/staff/returns")
@login_required("staff")
def staff_returns():
    db = get_db()
    pending = db.execute(
        """SELECT vr.*, r.pickup_date, r.return_date, r.branch,
                  v.name, v.plate, u.name AS customer_name, u.email AS customer_email
           FROM vehicle_returns vr
           JOIN reservations r ON r.id = vr.reservation_id
           JOIN vehicles v ON v.id = vr.vehicle_id
           JOIN users u ON u.id = vr.customer_id
           WHERE vr.inspection_status = 'pending'
           ORDER BY vr.actual_return_date, vr.id"""
    ).fetchall()
    recent = db.execute(
        """SELECT vr.*, v.name, v.plate, u.name AS customer_name, s.name AS inspector_name
           FROM vehicle_returns vr
           JOIN vehicles v ON v.id = vr.vehicle_id
           JOIN users u ON u.id = vr.customer_id
           LEFT JOIN users s ON s.id = vr.inspected_by
           WHERE vr.inspection_status != 'pending'
           ORDER BY vr.inspected_at DESC LIMIT 20"""
    ).fetchall()
    return render_template("staff_returns.html", pending=pending, recent=recent)


@app.post("/staff/returns/<int:return_id>/inspect")
@login_required("staff")
def inspect_return(return_id):
    outcome = request.form.get("outcome")
    notes = (request.form.get("inspection_notes") or "").strip()
    if outcome not in ("passed", "maintenance") or len(notes) > 500:
        abort(400)
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    returned = db.execute(
        "SELECT * FROM vehicle_returns WHERE id = ? AND inspection_status = 'pending'",
        [return_id]).fetchone()
    if returned is None:
        db.rollback()
        flash("This return has already been inspected or does not exist.")
        return redirect(url_for("staff_returns"))

    db.execute(
        """UPDATE vehicle_returns
           SET inspection_status = ?, inspection_notes = ?, inspected_by = ?,
               inspected_at = CURRENT_TIMESTAMP
           WHERE id = ?""",
        [outcome, notes, session["user_id"], return_id])
    if outcome == "passed":
        db.execute("UPDATE vehicles SET status = 'active' WHERE id = ? AND status != 'retired'",
                   [returned["vehicle_id"]])
    else:
        db.execute("UPDATE vehicles SET status = 'maintenance' WHERE id = ? AND status != 'retired'",
                   [returned["vehicle_id"]])
        description = notes or (
            f"Customer return inspection marked vehicle condition as {returned['vehicle_condition']}.")
        db.execute(
            """INSERT INTO damage_reports (vehicle_id, area, kind, description, source)
               VALUES (?, 'Other', 'Other', ?, 'customer')""",
            [returned["vehicle_id"], description[:500]])
    db.commit()
    flash("Return inspection saved. " +
          ("Vehicle is back in the available fleet." if outcome == "passed"
           else "Vehicle has been moved to maintenance."), "ok")
    return redirect(url_for("staff_returns"))

# ---------- Reservations and extension requests (staff) ----------

@app.get("/staff/reservations")
@login_required("staff")
def staff_reservations():
    db = get_db()
    view = request.args.get("view", "current")
    if view not in rentals.RESERVATION_VIEWS:
        view = "current"
    q = request.args.get("q", "").strip()
    rows = rentals.staff_reservations(db, date.today(), view, q)
    summary = db.execute(
        """SELECT COALESCE(SUM(status = 'approved'), 0) AS approved,
                  COALESCE(SUM(status = 'denied'), 0) AS denied,
                  COALESCE(SUM(extra_cost), 0) AS revenue FROM extension_requests""").fetchone()
    return render_template("staff_reservations.html", rows=rows, extensions=rentals.extension_log(db),
                           summary=summary, views=rentals.RESERVATION_VIEWS, extras=rentals.EXTRAS,
                           f={"view": view, "q": q})


@app.post("/staff/reservations/<int:reservation_id>/cancel")
@login_required("staff")
def cancel_reservation(reservation_id):
    db = get_db()
    cur = db.execute(
        "UPDATE reservations SET status = 'cancelled'"
        " WHERE id = ? AND status = 'confirmed' AND pickup_date > ?",
        [reservation_id, date.today().isoformat()])
    db.commit()
    if cur.rowcount:
        flash(f"Booking #{reservation_id} cancelled. The car is free for those dates again.", "ok")
    else:
        flash(f"Booking #{reservation_id} can't be cancelled. Only confirmed bookings that haven't "
              "been picked up yet can be cancelled.")
    return redirect(url_for("staff_reservations", view=request.form.get("view", "current"),
                            q=request.form.get("q", "")))

@app.post("/staff/reservations/<int:reservation_id>/extras")
@login_required("staff")
def edit_reservation_extras(reservation_id):
    """Staff add or remove extras (e.g. a child seat) on a booking; the total is recalculated."""
    db = get_db()
    booking = db.execute("SELECT * FROM reservations WHERE id = ?", [reservation_id]).fetchone()
    back = redirect(url_for("staff_reservations", view=request.form.get("view", "current"),
                            q=request.form.get("q", "")))
    if booking is None:
        flash("That booking doesn't exist.")
        return back
    car = db.execute("SELECT * FROM vehicles WHERE id = ?", [booking["vehicle_id"]]).fetchone()
    try:
        total = rentals.change_extras(db, booking, car, request.form.getlist("extras"), date.today())
    except ValueError as e:
        flash(str(e))
        return back
    extras = [e for e in request.form.getlist("extras") if e in rentals.EXTRAS]
    extras = [e for e in rentals.EXTRAS if e in extras]  # keep a stable order
    db.execute("UPDATE reservations SET extras = ?, total = ? WHERE id = ?",
               [",".join(extras), total, reservation_id])
    db.commit()
    flash(f"Booking #{reservation_id} updated. New total: ${total:.2f}.", "ok")
    return back

# ---------- Customer messages and FAQ editor (staff, SUP-1) ----------

@app.get("/staff/messages")
@login_required("staff")
def staff_messages():
    show = "answered" if request.args.get("show") == "answered" else "open"
    order = "m.created_at, m.id" if show == "open" else "m.replied_at DESC, m.id DESC"
    messages = get_db().execute(
        """SELECT m.*, u.name AS customer_name, u.email AS customer_email, s.name AS staff_name,
                  r.pickup_date, r.return_date, r.status AS booking_status, v.name AS vehicle_name
           FROM support_messages m
           JOIN users u ON u.id = m.user_id
           LEFT JOIN users s ON s.id = m.replied_by
           LEFT JOIN reservations r ON r.id = m.reservation_id
           LEFT JOIN vehicles v ON v.id = r.vehicle_id
           WHERE m.status = ? ORDER BY """ + order, [show]).fetchall()
    return render_template("staff_messages.html", messages=messages, show=show,
                           reply_max=support.MESSAGE_MAX)


@app.post("/staff/messages/<int:message_id>/reply")
@login_required("staff")
def reply_message(message_id):
    try:
        reply = support.parse_reply(request.form)
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("staff_messages", _anchor=f"m{message_id}"))
    db = get_db()
    cur = db.execute(
        """UPDATE support_messages SET status = 'answered', reply = ?, replied_by = ?,
                  replied_at = datetime('now', 'localtime'), customer_seen = 0
           WHERE id = ? AND status = 'open'""",
        [reply, session["user_id"], message_id])
    db.commit()
    if cur.rowcount:
        flash("Reply sent. The customer will see it on their Help page.", "ok")
    else:
        flash("This message has already been answered.")
    return redirect(url_for("staff_messages"))


@app.get("/staff/faq")
@login_required("staff")
def staff_faq():
    groups = support.faq_entries(get_db())
    return render_template("staff_faq.html", groups=groups, topics=[t for t, _ in groups],
                           placeholders=support.rule_values(), fill=support.fill,
                           limits={"topic": support.TOPIC_MAX, "question": support.QUESTION_MAX,
                                   "answer": support.ANSWER_MAX})


@app.post("/staff/faq")
@login_required("staff")
def add_faq():
    try:
        topic, question, answer = support.parse_faq(request.form)
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("staff_faq", _anchor="new"))
    db = get_db()
    # A new question goes at the end of its topic, or at the end of the page for a new topic.
    position = db.execute(
        "SELECT COALESCE((SELECT MAX(position) FROM faq_entries WHERE topic = ?),"
        " (SELECT MAX(position) FROM faq_entries), 0) + 1", [topic]).fetchone()[0]
    cur = db.execute("INSERT INTO faq_entries (topic, question, answer, position) VALUES (?, ?, ?, ?)",
                     [topic, question, answer, position])
    db.commit()
    flash("Question added to the help center.", "ok")
    return redirect(url_for("staff_faq", _anchor=f"faq{cur.lastrowid}"))


@app.post("/staff/faq/<int:entry_id>")
@login_required("staff")
def edit_faq(entry_id):
    db = get_db()
    if request.form.get("action") == "delete":
        db.execute("DELETE FROM faq_entries WHERE id = ?", [entry_id])
        db.commit()
        flash("Question removed from the help center.", "ok")
        return redirect(url_for("staff_faq"))
    try:
        topic, question, answer = support.parse_faq(request.form)
    except ValueError as e:
        flash(str(e))
        return redirect(url_for("staff_faq", _anchor=f"faq{entry_id}"))
    cur = db.execute("UPDATE faq_entries SET topic = ?, question = ?, answer = ? WHERE id = ?",
                     [topic, question, answer, entry_id])
    db.commit()
    if not cur.rowcount:
        abort(404)
    flash("FAQ saved. The help center shows the change straight away.", "ok")
    return redirect(url_for("staff_faq", _anchor=f"faq{entry_id}"))


@app.get("/staff/reports")
@login_required("staff")
def reports():
    today = date.today()
    try:
        start = date.fromisoformat(request.args.get("start", ""))
        end = date.fromisoformat(request.args.get("end", ""))
    except ValueError:
        start, end = today - timedelta(days=29), today
    try:
        report = rentals.utilization(get_db(), start, end)
    except ValueError as e:
        flash(str(e))
        start, end = end, start
        report = rentals.utilization(get_db(), start, end)
    return render_template("reports.html", report=report, start=start.isoformat(), end=end.isoformat())


@app.post("/staff/vehicles/<int:vehicle_id>/damage")
@login_required("staff")
def log_damage(vehicle_id):
    form = request.form
    if form.get("area") not in rentals.DAMAGE_AREAS or form.get("kind") not in rentals.DAMAGE_KINDS:
        flash("Pick a damage area and type.")
        return redirect(url_for("fleet", vehicle=vehicle_id))

    db = get_db()
    db.execute(
        "INSERT INTO damage_reports (vehicle_id, area, kind, description, source) VALUES (?, ?, ?, ?, 'staff')",
        [vehicle_id, form["area"], form["kind"], form.get("description", "").strip()[:500]])
    if form.get("out_of_service"):
        db.execute("UPDATE vehicles SET status = 'maintenance' WHERE id = ? AND status = 'active'", [vehicle_id])
    db.commit()
    flash("Damage logged.", "ok")
    return redirect(url_for("fleet", vehicle=vehicle_id))


@app.post("/staff/damage/<int:report_id>/status")
@login_required("staff")
def update_damage(report_id):
    status = request.form.get("status")
    if status not in rentals.DAMAGE_STATUSES:
        abort(400)
    db = get_db()
    report = db.execute("SELECT vehicle_id FROM damage_reports WHERE id = ?", [report_id]).fetchone()
    if report is None:
        abort(404)
    db.execute("UPDATE damage_reports SET status = ? WHERE id = ?", [status, report_id])
    db.commit()
    return redirect(url_for("fleet", vehicle=report["vehicle_id"]))


@app.post("/staff/vehicles/<int:vehicle_id>/service")
@login_required("staff")
def set_service(vehicle_id):
    status = "maintenance" if request.form.get("action") == "out" else "active"
    db = get_db()
    db.execute("UPDATE vehicles SET status = ? WHERE id = ? AND status != 'retired'", [status, vehicle_id])
    db.commit()
    return redirect(url_for("fleet", vehicle=vehicle_id))


if __name__ == "__main__":
    app.run(debug=True)
