# Car Rental System (Group 31, CP317)

A web app for a single-branch car rental company (Waterloo – King St N), built with Flask and SQLite.

- **Customer app** (phone-style layout): search and filter cars, view details and reserve, see rental history, extend a rental, return a car, read the Help & FAQ and message staff.
- **Staff portal** (desktop layout): vehicle availability dashboard, fleet management with a damage log and photo uploads, reservations and extension requests, return inspections, a customer message inbox, an FAQ editor, and a vehicle utilization report.

Everyone signs in on the same page, and the account's role decides which side of the app they see.

---

## 1. Environment requirements

| Requirement | Version / notes |
|---|---|
| Python | **3.10 or newer** (developed and tested on 3.11.9) |
| pip | Comes with Python |
| Python packages | `Flask 3.1.1`, `Werkzeug 3.1.3` (see [requirements.txt](requirements.txt)) |
| Database | SQLite (bundled with Python, nothing to install). Needs SQLite 3.31+ for generated columns. Every supported Python build includes it. |
| Browser | Any current Chrome, Edge, Firefox or Safari |
| OS | Windows, macOS or Linux |
| Network | Only needed for `pip install` and the Google Fonts stylesheet. The app works offline with fallback fonts. |

No database server, Node.js or build step is required.

## 2. Install and run

**Windows (PowerShell)**

```powershell
git clone <repo-url>
cd <repo-folder>
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

**macOS / Linux**

```bash
git clone <repo-url>
cd <repo-folder>
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000**. Stop the server with `Ctrl+C`.

On first run the app creates `rental.db` next to `app.py` and fills it with demo data. If PowerShell blocks `Activate.ps1`, run `Set-ExecutionPolicy -Scope Process Bypass` first, or skip the virtual environment and just run `pip install -r requirements.txt`.

## 3. Test accounts

All accounts use the password **`password`**.

| Email | Name | Role | Use it to test |
|---|---|---|---|
| `customer@example.com` | Alex Morgan | Customer | Searching, booking, rental history, **extensions**, self-service returns, messaging staff |
| `sam@example.com` | Sam Lee | Customer | A second customer. Owns the bookings that block some of Alex's extensions |
| `staff@example.com` | Jordan Patel | Staff | Dashboard, fleet, damage log, reservations, return inspections, messages, FAQ editor, reports |

The Help page (`/help`) is public and can be opened from the sign-in page without an account.

## 4. Demo data

The demo data is loaded by `seed()` in [db.py](db.py). **All booking dates are relative to today**, so the dashboard, history and reports always show realistic data whenever the app is run.

- **11 vehicles** across Compact, Sedan, SUV and Van, with photos. The Chrysler Pacifica is *in maintenance* and the Nissan Sentra is *retired*.
- **17 bookings**, including:
  - Alex's **Mitsubishi Mirage**: on rent now (picked up yesterday, due in 2 days). It can be extended up to the 30-day limit.
  - Alex's **Toyota Corolla**: picked up in 6 days, due in 9. Sam has the same car from day 10, so it can only be extended by 1 day. Use it to see an extension being limited or denied.
  - Alex's past rentals (one cancelled) for **Rental history**.
  - Sam's current and upcoming rentals, so the staff dashboard shows *On rent*, *Due back today* and *Reserved*.
- **3 damage reports** (one open on the RAV4, two on the Pacifica).
- **2 extension requests** for the staff Reservations page: Sam's Civic extension (approved) and an earlier request on Alex's Corolla (denied).
- **16 FAQ entries** in four topics, which staff can edit.
- **2 customer messages**: an open question from Alex about adding a child seat (waiting in the staff inbox), and one from Sam that staff have already answered.
- **1 customer return awaiting inspection.** Whenever staff sign in and the inspection queue is empty, a new return from Sam is added, so there is always one to inspect.

**Resetting the data:** stop the server, then run

```bash
python -m flask --app app init-db
```

or delete `rental.db`. The database is also rebuilt automatically if the schema version changes.

## 5. Running the tests

```bash
python -m unittest -v
```

There are 48 tests in [test_app.py](test_app.py), covering rental history, fleet management, the utilization report, rental extensions, staff reservations, the help center (FAQ, messages and the FAQ editor), the dashboard and vehicle returns. Each test uses its own temporary database, so your `rental.db` is not affected.

## 6. Configuration (optional)

| Environment variable | Default | Purpose |
|---|---|---|
| `SECRET_KEY` | `dev-only-change-me` | Signs the login session cookie. **Set a random value for any shared or deployed copy.** |
| `DATABASE` | `./rental.db` | Path to the SQLite database file |

Uploaded vehicle photos are saved to `static/cars/uploads/`, which git ignores. The maximum upload size is 5 MB, and only JPEG, PNG and WebP files are accepted.

## 7. Features and where to find them

### Sprint 01

| Story | Where |
|---|---|
| Filter Cars | Customer → **Search** (`/search`) |
| Vehicle Booking | Customer → **Search** → a car → *Reserve this car* (`/vehicles/<id>`) |
| Inventory Tracking | Staff → **Dashboard** (`/staff`) |
| Vehicle Damage | Staff → **Fleet** → a vehicle record → *Damage log* (`/staff/fleet`) |

### Sprint 02

| Story | Where |
|---|---|
| Rental History | Customer → **My Rentals** → *Rental history* (`/rentals`) |
| Manage Fleet (ADM-2) | Staff → **Fleet** → *+ Add vehicle*, *Edit details*, *Retire* / *Reinstate* |
| Vehicle Utilization Report (REP-1) | Staff → **Reports** (`/staff/reports`) |

### Sprint 03

| Story | Where |
|---|---|
| Rental Extension (RENT-1) | Customer → **My Rentals** → *Extend rental* on an upcoming or current booking. It is approved or denied instantly, and the extra cost is added to the total. |
| Help Center (SUP-1), part 1 | **Help** tab (`/help`). A searchable FAQ grouped by topic, also linked from the sign-in page. |
| Self-Service Vehicle Return (INV-2) | Customer → **My Rentals** → *Return vehicle*. Staff → **Returns & inspections** (`/staff/returns`) |
| Vehicle photo uploads | Staff → **Fleet** → *+ Add vehicle* / *Edit details* → Photo |

### Final release

| Story | Where |
|---|---|
| Help Center (SUP-1): contact staff | Customer → **Help** → *Contact staff* form at the bottom (`POST /help/messages`). Staff replies appear under *Your messages*, and the Help tab shows a dot while a reply is unread. |
| Help Center (SUP-1): staff inbox | Staff → **Messages** (`/staff/messages`). *Open* and *Answered* lists, with a reply form on each open message. The sidebar shows how many are open. |
| Help Center (SUP-1): FAQ editor | Staff → **Help center FAQ** (`/staff/faq`). Add, edit and delete questions. Answers can use `{max_days}`, `{tax}`, `{extras}` and `{branch}`, which are filled in from the booking rules. |
| Staff reservations and extension requests (RENT-1) | Staff → **Reservations** (`/staff/reservations`). Search and filter all bookings, cancel bookings that haven't been picked up, and see every extension request (approved or denied, with the reason). |

## 8. Project layout

```
app.py            Flask routes for the customer app and staff portal
rentals.py        Business rules: availability, pricing, inventory, history, extensions, returns, reports
support.py        Help center: default FAQ, booking-rule placeholders, message and FAQ validation
db.py             SQLite connection, init-db command and demo data
schema.sql        Tables, constraints and schema version
test_app.py       Unit tests
templates/        Jinja HTML pages (base_customer.html / base_staff.html layouts)
static/style.css  Styling based on the Milestone 02 mock-ups
static/cars/      Vehicle photos and their licence credits
docs/             Sprint write-ups and screenshots
```

## 9. Known limitations

- No payment is taken in the app. Totals are shown and stored, and customers pay at the branch counter.
- Customers can't cancel a booking themselves. They ask through *Contact staff*, and staff cancel it from **Reservations**.
- Accounts are demo accounts only. There is no sign-up or password reset.
- One branch, with dates only (no pick-up or return times).
- The development server (`python app.py`) runs in debug mode and is not meant for production.

## Credits

Vehicle photos are from Wikimedia Commons (CC BY-SA). See [static/cars/CREDITS.md](static/cars/CREDITS.md).
