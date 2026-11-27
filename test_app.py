"""Tests: rental history, fleet management (incl. damage records), the utilization report (Sprint 02),
rental extensions and the help center (Sprint 03).

Run with:  python -m unittest -v
"""
import io
import os
import tempfile
import unittest
from datetime import date, timedelta

DB_FILE = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["DATABASE"] = DB_FILE

import app as app_module  # noqa: E402  (DATABASE must be set first)
import db as database  # noqa: E402
import rentals  # noqa: E402

UPLOAD_DIR = tempfile.mkdtemp()
app_module.app.config["CAR_UPLOAD_DIR"] = UPLOAD_DIR  # keep test uploads out of static/
PNG = b"\x89PNG\r\n\x1a\n" + bytes(32)

TODAY = date.today()


def day(offset):
    return (TODAY + timedelta(days=offset)).isoformat()


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.app = app_module.app
        self.app.config["TESTING"] = True
        with self.app.app_context():
            database.reset_db()
        self.client = self.app.test_client()

    def login(self, email):
        return self.client.post("/login", data={"email": email, "password": "password"})

    def query(self, sql, params=()):
        with self.app.app_context():
            return database.get_db().execute(sql, params).fetchall()


class RentalHistoryTests(BaseCase):
    def test_history_only_has_this_customers_past_rentals_newest_first(self):
        with self.app.app_context():
            rows = rentals.rental_history(database.get_db(), 1, TODAY)
        self.assertTrue(rows)
        user_ids = {r[0] for r in self.query(
            "SELECT user_id FROM reservations WHERE id IN (%s)" % ",".join(str(r["id"]) for r in rows))}
        self.assertEqual(user_ids, {1})
        self.assertTrue(all(r["return_date"] < TODAY.isoformat() or r["status"] == "cancelled" for r in rows))
        pickups = [r["pickup_date"] for r in rows]
        self.assertEqual(pickups, sorted(pickups, reverse=True))

    def test_history_includes_duration_vehicle_and_cost(self):
        with self.app.app_context():
            r = rentals.rental_history(database.get_db(), 1, TODAY)[0]
        for key in ("id", "name", "year", "pickup_date", "return_date", "days", "total"):
            self.assertIn(key, r)
        self.assertEqual(r["days"], (date.fromisoformat(r["return_date"])
                                     - date.fromisoformat(r["pickup_date"])).days)

    def test_history_page_shows_own_rentals(self):
        self.login("customer@example.com")
        page = self.client.get("/rentals").get_data(as_text=True)
        self.assertIn("Rental history", page)
        self.assertIn("Toyota Sienna", page)  # one of Alex's past rentals
        self.assertNotIn("Kia Sorento", page)  # Sam's rental, must not leak

    def test_history_requires_login(self):
        self.assertEqual(self.client.get("/rentals").status_code, 302)


class FleetManagementTests(BaseCase):
    NEW_CAR = {"make": "Hyundai", "model": "Elantra", "year": "2024", "plate": "dfgh 101", "type": "Sedan",
               "seats": "5", "daily_rate": "52.50", "transmission": "Automatic", "fuel": "Gasoline",
               "status": "active"}

    def setUp(self):
        super().setUp()
        self.login("staff@example.com")

    def test_add_vehicle_appears_to_customers(self):
        resp = self.client.post("/staff/vehicles/new", data=self.NEW_CAR)
        self.assertEqual(resp.status_code, 302)
        row = self.query("SELECT * FROM vehicles WHERE plate = 'DFGH 101'")[0]
        self.assertEqual((row["name"], row["year"], row["seats"], row["daily_rate"]), ("Hyundai Elantra", 2024, 5, 52.5))
        with self.app.app_context():
            ids = [c["id"] for c in rentals.search_vehicles(database.get_db(), TODAY + timedelta(days=1),
                                                            TODAY + timedelta(days=2))]
        self.assertIn(row["id"], ids)

    def test_add_vehicle_rejects_bad_input_and_duplicate_plate(self):
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, "seats": "0"})
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, "daily_rate": "52.555"})
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, "plate": "CPDX 318"})  # Corolla's plate
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicles WHERE make = 'Hyundai'")[0][0], 0)

    def test_edit_vehicle_saves_changes(self):
        data = {**self.NEW_CAR, "make": "Toyota", "model": "Corolla", "plate": "CPDX 318", "daily_rate": "60"}
        self.client.post("/staff/vehicles/3/edit", data=data)
        row = self.query("SELECT * FROM vehicles WHERE id = 3")[0]
        self.assertEqual((row["daily_rate"], row["year"]), (60, 2024))

    def photo(self, data=PNG, name="car.png"):
        return {"photo": (io.BytesIO(data), name)}

    def test_add_vehicle_with_uploaded_photo(self):
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, **self.photo()},
                         content_type="multipart/form-data")
        image = self.query("SELECT image FROM vehicles WHERE plate = 'DFGH 101'")[0]["image"]
        self.assertTrue(image.startswith("uploads/") and image.endswith(".png"))
        with open(os.path.join(UPLOAD_DIR, image.removeprefix("uploads/")), "rb") as f:
            self.assertEqual(f.read(), PNG)

    def test_add_vehicle_rejects_non_image_photo(self):
        self.client.post("/staff/vehicles/new", data={**self.NEW_CAR, **self.photo(b"not an image", "car.png")},
                         content_type="multipart/form-data")
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicles WHERE plate = 'DFGH 101'")[0][0], 0)

    def test_edit_vehicle_replaces_photo_and_keeps_it_otherwise(self):
        data = {**self.NEW_CAR, "make": "Toyota", "model": "Corolla", "plate": "CPDX 318"}
        self.client.post("/staff/vehicles/3/edit", data={**data, **self.photo()}, content_type="multipart/form-data")
        image = self.query("SELECT image FROM vehicles WHERE id = 3")[0]["image"]
        self.assertTrue(image.startswith("uploads/"))
        self.client.post("/staff/vehicles/3/edit", data=data)  # no new photo chosen
        self.assertEqual(self.query("SELECT image FROM vehicles WHERE id = 3")[0]["image"], image)

    def test_retire_vehicle_hides_it_from_customers(self):
        self.client.post("/staff/vehicles/2/retire", data={"action": "retire"})  # Kia Rio, no bookings
        self.assertEqual(self.query("SELECT status FROM vehicles WHERE id = 2")[0][0], "retired")
        self.login("customer@example.com")
        self.assertEqual(self.client.get(f"/vehicles/2?pickup={day(1)}&dropoff={day(2)}").status_code, 404)

    def test_cannot_retire_vehicle_with_upcoming_booking(self):
        self.client.post("/staff/vehicles/8/retire", data={"action": "retire"})  # Sorento booked tomorrow
        self.assertEqual(self.query("SELECT status FROM vehicles WHERE id = 8")[0][0], "active")

    def test_damage_records_are_created_and_retrieved_for_correct_vehicle(self):
        self.client.post("/staff/vehicles/2/damage", data={"area": "Hood", "kind": "Dent", "description": "Hail"})
        rows = self.query("SELECT vehicle_id, area, kind FROM damage_reports WHERE description = 'Hail'")
        self.assertEqual([tuple(r) for r in rows], [(2, "Hood", "Dent")])
        page = self.client.get("/staff/fleet?vehicle=2").get_data(as_text=True)
        self.assertIn("Hail", page)
        self.assertNotIn("Hail", self.client.get("/staff/fleet?vehicle=3").get_data(as_text=True))

    def test_customers_cannot_manage_fleet(self):
        self.login("customer@example.com")
        self.client.post("/staff/vehicles/new", data=self.NEW_CAR)
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicles WHERE make = 'Hyundai'")[0][0], 0)


class UtilizationReportTests(BaseCase):
    def test_overlap_days_clips_to_range(self):
        d = date(2026, 1, 10)
        self.assertEqual(rentals.overlap_days(d, d + timedelta(days=5), d, d + timedelta(days=9)), 5)
        self.assertEqual(rentals.overlap_days(d - timedelta(days=3), d + timedelta(days=2), d, d + timedelta(days=9)), 2)
        self.assertEqual(rentals.overlap_days(d + timedelta(days=8), d + timedelta(days=20), d, d + timedelta(days=9)), 2)
        self.assertEqual(rentals.overlap_days(d - timedelta(days=5), d, d, d + timedelta(days=9)), 0)

    def test_report_counts_match_hand_calculation(self):
        with self.app.app_context():
            db = database.get_db()
            db.execute("DELETE FROM reservations")
            db.executemany(
                "INSERT INTO reservations (user_id, vehicle_id, pickup_date, return_date, branch, total, status)"
                " VALUES (1, ?, ?, ?, 'x', 0, ?)",
                [(6, "2026-03-01", "2026-03-05", "confirmed"),   # SUV, 4 days in range
                 (7, "2026-02-27", "2026-03-03", "confirmed"),   # SUV, 2 days in range (Mar 1-2)
                 (3, "2026-03-09", "2026-03-15", "confirmed"),   # Sedan, 2 days in range (Mar 9-10)
                 (4, "2026-03-02", "2026-03-04", "cancelled"),   # ignored
                 (11, "2026-04-01", "2026-04-03", "confirmed")])  # outside range
            db.commit()
            report = rentals.utilization(db, date(2026, 3, 1), date(2026, 3, 10))
        by_type = {r["type"]: r for r in report["rows"]}
        self.assertEqual(report["range_days"], 10)
        self.assertEqual((by_type["SUV"]["rentals"], by_type["SUV"]["rental_days"], by_type["SUV"]["fleet"]), (2, 6, 4))
        self.assertEqual(by_type["SUV"]["utilization"], 15.0)  # 6 / (4 cars * 10 days)
        self.assertEqual(by_type["SUV"]["avg_length"], 4.0)
        self.assertEqual((by_type["Sedan"]["rentals"], by_type["Sedan"]["rental_days"], by_type["Sedan"]["fleet"]), (1, 2, 2))
        self.assertEqual(by_type["Van"]["rentals"], 0)
        self.assertEqual(report["totals"]["rentals"], 3)

    def test_rejects_reversed_range(self):
        with self.app.app_context(), self.assertRaises(ValueError):
            rentals.utilization(database.get_db(), date(2026, 3, 10), date(2026, 3, 1))

    def test_report_page(self):
        self.login("staff@example.com")
        page = self.client.get(f"/staff/reports?start={day(-60)}&end={day(0)}").get_data(as_text=True)
        self.assertIn("Vehicle utilization report", page)
        self.assertIn("SUV", page)
        self.login("customer@example.com")
        self.assertEqual(self.client.get("/staff/reports").status_code, 302)


class RentalExtensionTests(BaseCase):
    # Seed data: Alex (user 1) has booking 5 (Mirage, day -1 -> day 2, nothing after it)
    # and booking 6 (Corolla, day 6 -> day 9). Sam has the Corolla from day 10 (booking 4).
    MIRAGE, COROLLA = 5, 6

    def setUp(self):
        super().setUp()
        self.login("customer@example.com")

    def booking(self, rid):
        return self.query("SELECT * FROM reservations WHERE id = ?", [rid])[0]

    def extend(self, rid, new_return):
        return self.client.post(f"/rentals/{rid}/extend", data={"return_date": new_return})

    def test_seed_bookings_are_alexs(self):
        for rid in (self.MIRAGE, self.COROLLA):
            self.assertEqual(self.booking(rid)["user_id"], 1)

    def test_extension_approved_moves_return_date_and_adds_cost(self):
        before = self.booking(self.MIRAGE)
        self.extend(self.MIRAGE, day(4))
        after = self.booking(self.MIRAGE)
        self.assertEqual(after["return_date"], day(4))
        self.assertAlmostEqual(after["total"], before["total"] + round(39 * 2 * 1.13, 2), places=2)
        req = self.query("SELECT * FROM extension_requests WHERE reservation_id = ?", [self.MIRAGE])[0]
        self.assertEqual((req["status"], req["old_return_date"]), ("approved", day(2)))

    def test_extension_denied_when_car_booked_by_someone_else(self):
        resp = self.extend(self.COROLLA, day(12))  # Sam picks the Corolla up on day 10
        self.assertEqual(self.booking(self.COROLLA)["return_date"], day(9))
        self.assertIn("latest you can extend to is " + day(10),
                      self.client.get(resp.headers["Location"]).get_data(as_text=True))
        req = self.query("SELECT status FROM extension_requests WHERE reservation_id = ?", [self.COROLLA])
        self.assertEqual(req[0]["status"], "denied")

    def test_extension_up_to_next_pickup_is_allowed(self):
        self.extend(self.COROLLA, day(10))  # returning the morning Sam picks it up is fine
        self.assertEqual(self.booking(self.COROLLA)["return_date"], day(10))

    def test_extension_rejects_earlier_date_and_max_length(self):
        self.extend(self.MIRAGE, day(1))
        self.extend(self.MIRAGE, day(-1 + rentals.MAX_RENTAL_DAYS + 1))
        self.assertEqual(self.booking(self.MIRAGE)["return_date"], day(2))
        self.extend(self.MIRAGE, day(-1 + rentals.MAX_RENTAL_DAYS))
        self.assertEqual(self.booking(self.MIRAGE)["return_date"], day(-1 + rentals.MAX_RENTAL_DAYS))

    def test_extension_denied_when_vehicle_in_maintenance(self):
        with self.app.app_context():
            db = database.get_db()
            db.execute("UPDATE vehicles SET status = 'maintenance' WHERE id = 1")
            db.commit()
        self.extend(self.MIRAGE, day(4))
        self.assertEqual(self.booking(self.MIRAGE)["return_date"], day(2))

    def test_cannot_extend_someone_elses_or_past_booking(self):
        self.assertEqual(self.extend(1, day(6)).status_code, 404)  # Sam's Civic
        self.assertEqual(self.booking(1)["return_date"], day(3))
        past = self.query("SELECT id FROM reservations WHERE user_id = 1 AND return_date < ?", [day(0)])[0]["id"]
        self.extend(past, day(3))
        self.assertLess(self.booking(past)["return_date"], day(0))

    def test_extension_limit_shown_on_my_rentals(self):
        page = self.client.get("/rentals").get_data(as_text=True)
        self.assertIn("Extend rental", page)
        self.assertIn(f'max="{day(10)}"', page)  # Corolla capped at Sam's pickup


class HelpCenterTests(BaseCase):
    def test_help_page_is_public_and_lists_faq(self):
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn("Help &amp; FAQ", page)
        self.assertIn("Can I keep the car longer?", page)

    def test_faq_uses_live_business_rules(self):
        page = self.client.get("/help").get_data(as_text=True)
        self.assertIn(f"Up to {rentals.MAX_RENTAL_DAYS} days", page)
        self.assertIn(f"{rentals.TAX_RATE * 100:.0f}% tax", page)

    def test_help_tab_enabled_for_customers(self):
        self.login("customer@example.com")
        page = self.client.get("/search").get_data(as_text=True)
        self.assertIn('href="/help"', page)


class VehicleReturnTests(BaseCase):
    MIRAGE = 5  # Alex's Mirage, on rent since yesterday

    def submit(self, rid=MIRAGE, **overrides):
        data = {"odometer": "12345", "fuel_level": "80", "vehicle_condition": "good", "customer_notes": "All good"}
        return self.client.post(f"/rentals/{rid}/return", data={**data, **overrides})

    def test_customer_return_then_staff_inspection(self):
        self.login("customer@example.com")
        self.assertIn("Return vehicle", self.client.get("/rentals").get_data(as_text=True))
        self.assertEqual(self.client.get(f"/rentals/{self.MIRAGE}/return").status_code, 200)
        self.submit()
        ret = self.query("SELECT * FROM vehicle_returns WHERE reservation_id = ?", [self.MIRAGE])[0]
        self.assertEqual((ret["odometer"], ret["inspection_status"]), (12345, "pending"))
        # Returned bookings can no longer be extended
        self.client.post(f"/rentals/{self.MIRAGE}/extend", data={"return_date": day(4)})
        self.assertEqual(self.query("SELECT return_date FROM reservations WHERE id = ?", [self.MIRAGE])[0][0], day(2))

        self.login("staff@example.com")
        self.assertIn("Mitsubishi Mirage", self.client.get("/staff/returns").get_data(as_text=True))
        self.client.post(f"/staff/returns/{ret['id']}/inspect", data={"outcome": "passed"})
        self.assertEqual(self.query("SELECT inspection_status FROM vehicle_returns")[0][0], "passed")
        with self.app.app_context():  # returned early and passed, so the car is free again
            self.assertTrue(rentals.is_available(database.get_db(), 1, TODAY, TODAY + timedelta(days=1)))

    def test_staff_always_have_a_pending_return_to_inspect(self):
        self.login("staff@example.com")
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicle_returns WHERE inspection_status = 'pending'")[0][0], 1)
        self.login("staff@example.com")  # one is already waiting, so no extra return is made
        pending = self.query("SELECT * FROM vehicle_returns WHERE inspection_status = 'pending'")
        self.assertEqual(len(pending), 1)
        self.client.post(f"/staff/returns/{pending[0]['id']}/inspect", data={"outcome": "passed"})
        self.login("staff@example.com")  # inspected, so a new one shows up on the next login
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicle_returns WHERE inspection_status = 'pending'")[0][0], 1)

    def test_return_rejects_bad_input_and_other_customers(self):
        self.login("customer@example.com")
        self.submit(fuel_level="150")
        self.assertEqual(self.query("SELECT COUNT(*) FROM vehicle_returns")[0][0], 0)
        self.assertEqual(self.submit(rid=1).status_code, 404)  # Sam's Civic


if __name__ == "__main__":
    unittest.main()
